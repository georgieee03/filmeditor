"""Per-project named Codex chat persistence and lifecycle regressions."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import unittest

from film.codex import Codex, normalize_token_usage
from film.core import Workspace
from film.desktop import DesktopSession


def usage(total):
    return {
        'total': {'totalTokens': total, 'inputTokens': total - 2, 'cachedInputTokens': 0,
                  'cacheWriteInputTokens': 0, 'outputTokens': 2, 'reasoningOutputTokens': 0},
        'last': {'totalTokens': 2, 'inputTokens': 1, 'cachedInputTokens': 0,
                 'cacheWriteInputTokens': 0, 'outputTokens': 1, 'reasoningOutputTokens': 0},
        'modelContextWindow': 128000,
    }


class ChatCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'workspace'
        self.workspace = Workspace(self.root)
        self.codex = Codex(self.workspace)

    def tearDown(self):
        self.codex.close()
        self.workspace.close()
        self.tmp.cleanup()

    def receive_usage(self, thread_id, count):
        self.codex.on_message({
            'method': 'thread/tokenUsage/updated',
            'params': {'threadId': thread_id, 'tokenUsage': usage(count)},
        })

    def test_legacy_history_and_thread_usage_migrate_once_and_survive_restart(self):
        self.codex.close()
        (self.root / '.film/chats.json').unlink()
        history = [
            {'id': 7, 'kind': 'user', 'data': {'text': 'Keep this prompt'}},
            {'id': 8, 'kind': 'message', 'data': {'item_id': 'm1', 'text': 'Keep this reply'}},
        ]
        legacy_path = self.root / '.film/chat.json'
        original_bytes = json.dumps(history, ensure_ascii=False).encode()
        legacy_path.write_bytes(original_bytes)
        self.workspace.data['thread_id'] = 'remote-legacy'
        self.workspace.data['codex_token_usage_thread_id'] = 'remote-legacy'
        self.workspace.data['codex_token_usage'] = usage(321)
        self.workspace.save()

        migrated = Codex(self.workspace)
        catalog_path = self.root / '.film/chats.json'
        catalog = json.loads(catalog_path.read_text())
        chat = catalog['chats'][0]
        chat_id = chat['id']
        self.assertEqual(catalog['active_chat_id'], chat_id)
        self.assertEqual(chat['history'], history)
        self.assertEqual(chat['thread_id'], 'remote-legacy')
        self.assertEqual(chat['token_usage'], normalize_token_usage(usage(321)))
        self.assertEqual(legacy_path.read_bytes(), original_bytes)
        self.assertEqual(migrated.snapshot()['token_usage'], normalize_token_usage(usage(321)))

        reopened = Codex(self.workspace)
        self.assertEqual(reopened.catalog.active_id, chat_id)
        self.assertEqual([event['data'].get('text') for event in reopened.snapshot()['events']],
                         ['Keep this prompt', 'Keep this reply'])
        self.assertEqual(reopened.snapshot()['token_usage'], normalize_token_usage(usage(321)))
        reopened.close()

    def test_a_to_b_to_a_restores_separate_history_and_usage_across_restart(self):
        self.codex._activate_thread('remote-a')
        self.receive_usage('remote-a', 111)
        self.codex.event('user', {'text': 'A prompt'})
        self.codex.event('message', {'item_id': 'a1', 'text': 'A reply'})
        chat_a = self.codex.catalog.active_id

        created = self.codex.create_chat('Second pass')
        chat_b = created['active_chat_id']
        self.codex._activate_thread('remote-b')
        self.receive_usage('remote-b', 222)
        self.codex.event('user', {'text': 'B prompt'})
        self.codex.event('message', {'item_id': 'b1', 'text': 'B reply'})

        self.codex.switch_chat(chat_a)
        state_a = self.codex.snapshot()
        self.assertEqual(state_a['active_chat_id'], chat_a)
        self.assertEqual(state_a['token_usage'], normalize_token_usage(usage(111)))
        self.assertEqual([event['data'].get('text') for event in state_a['events']
                          if event['kind'] in ('user', 'message')], ['A prompt', 'A reply'])

        self.codex.switch_chat(chat_b)
        state_b = self.codex.snapshot()
        self.assertEqual(state_b['token_usage'], normalize_token_usage(usage(222)))
        self.assertEqual([event['data'].get('text') for event in state_b['events']
                          if event['kind'] in ('user', 'message')], ['B prompt', 'B reply'])

        reopened = Codex(self.workspace)
        self.assertEqual(reopened.catalog.active_id, chat_b)
        self.assertEqual(reopened.snapshot()['token_usage'], normalize_token_usage(usage(222)))
        self.assertEqual([event['data'].get('text') for event in reopened.snapshot()['events']
                          if event['kind'] in ('user', 'message')], ['B prompt', 'B reply'])
        self.assertEqual(reopened.catalog.get(chat_a)['token_usage'], normalize_token_usage(usage(111)))
        reopened.close()

    def test_create_switch_rename_and_archive_reject_during_busy_or_starting(self):
        first_id = self.codex.catalog.active_id
        second_id = self.codex.create_chat('Second')['active_chat_id']
        self.codex.busy = True
        for operation in (
            lambda: self.codex.create_chat('Busy'),
            lambda: self.codex.switch_chat(first_id),
            lambda: self.codex.rename_chat(first_id, 'Busy rename'),
            lambda: self.codex.archive_chat(first_id),
        ):
            with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, 'current Codex turn'):
                operation()
        self.codex.busy = False

        self.codex.start_lock.acquire()
        started = threading.Event()
        outcome = []

        def change_while_starting():
            started.set()
            try:
                self.codex.switch_chat(first_id)
            except Exception as error:
                outcome.append(error)

        worker = threading.Thread(target=change_while_starting)
        worker.start()
        self.assertTrue(started.wait(2))
        with self.codex.lock:
            self.codex.busy = True
        self.codex.start_lock.release()
        worker.join(3)
        self.codex.busy = False
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(outcome), 1)
        self.assertIsInstance(outcome[0], ValueError)
        self.assertEqual(self.codex.catalog.active_id, second_id)

    def test_delayed_switch_rejects_a_send_bound_to_the_previous_local_chat(self):
        from unittest.mock import Mock

        first_id = self.codex.catalog.active_id
        second_id = self.codex.create_chat('Second')['active_chat_id']
        self.codex.switch_chat(first_id)
        save_catalog = self.codex.catalog.save
        save_entered = threading.Event()
        release_save = threading.Event()
        switch_result = []
        send_started = threading.Event()
        send_result = []

        def delayed_save(*args, **kwargs):
            save_entered.set()
            if not release_save.wait(3):
                raise TimeoutError('test did not release the chat switch')
            return save_catalog(*args, **kwargs)

        self.codex.catalog.save = delayed_save
        def switch_chat():
            try:
                switch_result.append(self.codex.switch_chat(second_id))
            except Exception as error:
                switch_result.append(error)

        def send_from_old_chat():
            send_started.set()
            try:
                send_result.append(self.codex.start('Old chat prompt', local_chat_id=first_id))
            except Exception as error:
                send_result.append(error)

        self.codex.connect = Mock(side_effect=AssertionError('stale chat send must fail before connect'))
        switcher = threading.Thread(target=switch_chat)
        sender = threading.Thread(target=send_from_old_chat)
        switcher.start()
        try:
            self.assertTrue(save_entered.wait(2))
            sender.start()
            self.assertTrue(send_started.wait(2))
        finally:
            release_save.set()
        switcher.join(3)
        sender.join(3)
        self.codex.catalog.save = save_catalog

        self.assertFalse(switcher.is_alive())
        self.assertFalse(sender.is_alive())
        self.assertEqual(switch_result[0]['active_chat_id'], second_id)
        self.assertIsInstance(send_result[0], ValueError)
        self.assertRegex(str(send_result[0]), 'Active chat changed')
        self.codex.connect.assert_not_called()

    @unittest.skipUnless(shutil.which('node'), 'Node.js required for embedded chat-manager race test')
    def test_chat_manager_serializes_mutations_and_ignores_superseded_response(self):
        root = Path(__file__).parents[1]
        script = r'''const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const elements=new Map();
function makeElement(id){return {id,value:'',textContent:'',disabled:false,children:[],
  replaceChildren(...items){this.children=items;},append(...items){this.children.push(...items);},
  setAttribute(){},showModal(){this.open=true;},close(){this.open=false;},focus(){},select(){}};}
function $(id){if(!elements.has(id))elements.set(id,makeElement(id));return elements.get(id);}
global.document={getElementById:$,createElement:tag=>makeElement(tag)};
global.window={};
vm.runInThisContext(fs.readFileSync('web/chats.js','utf8'),{filename:'web/chats.js'});
const requests=[];let running=0,maxRunning=0,beforeChanges=0,failures=0;const changed=[];
const context={
  api(route,body){running++;maxRunning=Math.max(maxRunning,running);return new Promise(resolve=>requests.push({route,body,resolve(value){running--;resolve(value);}}));},
  beforeChange(){beforeChanges++;},changed(snapshot){changed.push(snapshot.active_chat_id);},
  failed(){failures++;},notice(){},isBusy(){return false;}
};
const manager=window.FilmEditorChatManager;
manager.initialize(context);
manager.render({active_chat_id:'A',epoch:'eA',chats:[{id:'A',name:'Alpha'},{id:'B',name:'Beta'}]},false);
(async()=>{
  $('chat-select').value='B';
  const switchPending=$('chat-select').onchange();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(requests.length,1);
  assert.equal(requests[0].route,'/api/codex/chats/switch');
  $('new-chat').onclick();
  $('chat-name-input').value='Gamma';
  const createPending=$('chat-name-form').onsubmit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(requests.length,1,'second mutation waits for the first');
  assert.equal($('chat-select').disabled,true);
  assert.equal($('new-chat').disabled,true);
  assert.equal(beforeChanges,1,'one queued mutation window invalidates polling once');
  requests[0].resolve({active_chat_id:'B',epoch:'eB',chats:[{id:'A',name:'Alpha'},{id:'B',name:'Beta'}]});
  await switchPending;
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(manager.activeId(),'A','superseded response must not update the view');
  assert.equal(changed.length,0);
  assert.equal(requests.length,2);
  assert.equal(requests[1].route,'/api/codex/chats/create');
  requests[1].resolve({active_chat_id:'C',epoch:'eC',chats:[{id:'A',name:'Alpha'},{id:'B',name:'Beta'},{id:'C',name:'Gamma'}]});
  await createPending;
  assert.equal(maxRunning,1,'chat mutation API requests must not overlap');
  assert.deepEqual(changed,['C']);
  assert.equal(manager.activeId(),'C');
  assert.equal($('new-chat').disabled,false);
  assert.equal(failures,0);
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        result = subprocess.run(['node', '-e', script], cwd=root, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_retired_rpc_generation_drops_callbacks_without_thread_id(self):
        from unittest.mock import Mock

        old_rpc = Mock()
        self.codex.rpc = old_rpc
        old_generation = self.codex.rpc_generation
        self.codex.create_chat('Fresh')
        self.assertIsNone(self.codex.rpc)
        old_rpc.close.assert_called_once_with()
        before = self.codex.snapshot()['events']

        self.codex.on_message({
            'method': 'item/agentMessage/delta',
            'params': {'itemId': 'late', 'delta': 'from old chat'},
        }, rpc=old_rpc, generation=old_generation)
        self.assertEqual(self.codex.snapshot()['events'], before)

        current_rpc = Mock()
        self.codex.rpc = current_rpc
        self.codex.on_message({
            'method': 'item/agentMessage/delta',
            'params': {'itemId': 'new', 'delta': 'current chat'},
        }, rpc=current_rpc, generation=self.codex.rpc_generation)
        self.assertEqual(self.codex.snapshot()['events'][-1]['data']['text'], 'current chat')

    def test_archive_keeps_history_and_remote_thread_and_never_archives_last_chat(self):
        chat_a = self.codex.catalog.active_id
        self.codex._activate_thread('remote-a')
        self.codex.event('user', {'text': 'A history'})
        chat_b = self.codex.create_chat('B')['active_chat_id']
        self.codex._activate_thread('remote-b')
        self.codex.event('message', {'item_id': 'b1', 'text': 'B history'})
        chat_c = self.codex.create_chat('C')['active_chat_id']
        self.codex._activate_thread('remote-c')
        self.codex.event('message', {'item_id': 'c1', 'text': 'C history'})

        archived = self.codex.archive_chat(chat_c)
        self.assertEqual(archived['active_chat_id'], chat_a)
        saved_c = self.codex.catalog.get(chat_c)
        self.assertTrue(saved_c['archived'])
        self.assertEqual(saved_c['thread_id'], 'remote-c')
        self.assertEqual(saved_c['history'][0]['data']['text'], 'C history')
        self.assertEqual(self.codex.catalog.get(chat_a)['history'][0]['data']['text'], 'A history')

        self.codex.archive_chat(chat_b)
        from unittest.mock import Mock
        active_rpc = Mock()
        generation = self.codex.rpc_generation
        self.codex.rpc = active_rpc
        with self.assertRaisesRegex(ValueError, 'at least one available chat'):
            self.codex.archive_chat(chat_a)
        self.assertIs(self.codex.rpc, active_rpc)
        self.assertEqual(self.codex.rpc_generation, generation)
        active_rpc.close.assert_not_called()
        self.assertFalse(self.codex.catalog.get(chat_a)['archived'])

    def test_chat_names_are_text_and_api_is_available_in_desktop_and_web_routes(self):
        name = '<img src=x onerror=alert(1)>'
        state = self.codex.create_chat(name)
        self.assertEqual(next(chat['name'] for chat in state['chats'] if chat['id'] == state['active_chat_id']), name)

        html = (Path(__file__).parents[1] / 'web/index.html').read_text()
        script = (Path(__file__).parents[1] / 'web/chats.js').read_text()
        identifiers = set(re.findall(r'id="([^"]+)"', html))
        referenced = set(re.findall(r"\$\('([^']+)'\)", script))
        self.assertFalse(referenced - identifiers)
        self.assertIn('option.textContent=chat.name', script)
        self.assertNotIn('innerHTML', script)
        self.assertIn('/chats.js', html)
        self.assertIn('/chats.css', html)

        session = DesktopSession(self.workspace, project_id='legacy')
        self.assertEqual(session.api('/api/codex/chats')['active_chat_id'], state['active_chat_id'])
        self.assertEqual(session.api('/api/codex/chats/create', {'name': 'Desktop route'})['chats'][-1]['name'], 'Desktop route')
        session.codex.close()


if __name__ == '__main__':
    unittest.main()
