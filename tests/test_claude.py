"""Claude Code stream-json provider: process contract, event normalization and chats."""
import base64
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from film import assistant
from film.claude import Claude, tool_summary, usage_breakdown
from film.codex import Codex
from film.core import Workspace

FIXTURE=Path(__file__).with_name('fixture_claude.py').resolve()
PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=')


def wait_until(predicate, timeout=15):
    deadline=time.time()+timeout
    while time.time()<deadline:
        if predicate(): return
        time.sleep(.02)
    raise AssertionError('condition not reached')


class ClaudeProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.args=Path(self.tmp.name)/'args.jsonl'
        self.env=mock.patch.dict(os.environ,{'FILM_CLAUDE':str(FIXTURE),'FILM_FIXTURE_CLAUDE_ARGS':str(self.args)})
        self.env.start()
        self.ws=Workspace(Path(self.tmp.name)/'workspace')
        self.claude=Claude(self.ws)

    def tearDown(self):
        self.claude.close(); self.ws.close(); self.env.stop(); self.tmp.cleanup()

    def launches(self):
        return [json.loads(line) for line in self.args.read_text().splitlines()]

    def kinds(self):
        return [event['kind'] for event in self.claude.snapshot()['events']]

    def test_default_provider_is_claude_and_codex_remains_selectable(self):
        self.assertIs(assistant.provider_class(),Claude)
        with mock.patch.dict(os.environ,{'FILM_AI_PROVIDER':'codex'}):
            self.assertIs(assistant.provider_class(),Codex)
        with mock.patch.dict(os.environ,{'FILM_AI_PROVIDER':'other'}):
            with self.assertRaises(ValueError): assistant.provider_class()

    def test_models_come_from_initialize_with_effort_levels(self):
        result=self.claude.models()
        self.assertEqual(result['provider'],'claude')
        self.assertEqual(result['account'],{'type':'fixture','provider':'firstParty'})
        self.assertEqual([m['model'] for m in result['models']],['default','haiku'])
        self.assertEqual(result['models'][0]['supportedReasoningEfforts'],['low','high'])
        self.assertEqual(result['models'][1]['supportedReasoningEfforts'],[])
        self.assertIn('claude-fixture',result['models'][0]['displayName'])

    def test_signed_out_cli_is_refused_before_launch(self):
        with mock.patch.dict(os.environ,{'FILM_FIXTURE_CLAUDE_LOGGED_OUT':'1'}):
            with self.assertRaisesRegex(ValueError,'claude auth login'): self.claude.models()
        self.assertIsNone(self.claude.rpc)
        self.assertFalse(self.args.exists())

    def test_full_access_turn_streams_text_hides_thinking_and_records_usage(self):
        started=self.claude.start('Edit my film')
        self.assertEqual(started['chat_id'],self.claude.catalog.active_id)
        wait_until(lambda:not self.claude.busy)
        launch=self.launches()[0]
        self.assertIn('--dangerously-skip-permissions',launch)
        self.assertEqual(launch[launch.index('--permission-mode')+1],'bypassPermissions')
        self.assertNotIn('--resume',launch)
        self.assertIn('mcp__filmeditor__',launch[launch.index('--append-system-prompt')+1])
        state=self.claude.snapshot()
        text=json.dumps(state)
        self.assertNotIn('DO NOT DISPLAY',text)
        self.assertNotIn('SUBAGENT TEXT HIDDEN',text)
        messages=[e for e in state['events'] if e['kind']=='message']
        deltas=[e for e in state['events'] if e['kind']=='text']
        self.assertEqual([m['data']['text'] for m in messages],['Fixture Claude response.'])
        self.assertEqual({d['data']['item_id'] for d in deltas},{messages[0]['data']['item_id']})
        activity=[e['data'] for e in state['events'] if e['kind']=='activity']
        self.assertEqual([(a['tool'],a['status']) for a in activity],[('film_assets','running'),('film_assets','completed')])
        self.assertEqual(state['events'][-1],{**state['events'][-1],'kind':'finished','data':{'status':'completed','error':None}})
        usage=state['token_usage']
        self.assertEqual(usage['total']['inputTokens'],115)
        self.assertEqual(usage['total']['cachedInputTokens'],100)
        self.assertEqual(usage['total']['reasoningOutputTokens'],3)
        self.assertEqual(usage['modelContextWindow'],1000000)
        self.assertEqual(self.claude.chat['claude_session_id'],'fixture-session')
        self.assertIsNone(self.claude.chat['thread_id'])

        self.claude.start('Again')
        wait_until(lambda:not self.claude.busy)
        self.assertEqual(len(self.launches()),1,'an idle chat reuses its running CLI process')
        self.assertEqual(self.claude.snapshot()['token_usage']['total']['inputTokens'],230)

    def test_session_resumes_after_restart_and_model_change(self):
        self.claude.start('First'); wait_until(lambda:not self.claude.busy)
        self.claude.start('Faster',model='haiku',effort='low'); wait_until(lambda:not self.claude.busy)
        second=self.launches()[-1]
        self.assertEqual(second[second.index('--resume')+1],'fixture-session')
        self.assertEqual(second[second.index('--model')+1],'haiku')
        self.assertEqual(second[second.index('--effort')+1],'low')
        self.claude.models()
        self.assertEqual(len(self.launches()),2,'listing models reuses the running process')
        self.claude.start('Back to default'); wait_until(lambda:not self.claude.busy)
        third=self.launches()[-1]
        self.assertEqual(len(self.launches()),3)
        self.assertNotIn('--model',third); self.assertNotIn('--effort',third)
        self.claude.close()
        reopened=Claude(self.ws)
        try:
            self.assertEqual(reopened.snapshot()['token_usage']['total']['inputTokens'],345)
            reopened.start('After restart'); wait_until(lambda:not reopened.busy)
            self.assertEqual(self.launches()[-1][self.launches()[-1].index('--resume')+1],'fixture-session')
        finally: reopened.close()

    def test_new_chat_does_not_resume_previous_session_or_codex_thread(self):
        self.claude.chat['thread_id']='codex-thread-must-not-resume'
        self.claude.start('First'); wait_until(lambda:not self.claude.busy)
        self.assertNotIn('--resume',self.launches()[0])
        self.claude.create_chat('Second')
        self.assertIsNone(self.claude.snapshot()['token_usage'])
        self.claude.start('Fresh'); wait_until(lambda:not self.claude.busy)
        self.assertNotIn('--resume',self.launches()[-1])

    def test_prompting_modes_map_to_claude_permission_modes(self):
        self.claude.configure('ask')
        self.claude.start('BASH please'); wait_until(lambda:self.claude.snapshot()['approvals'])
        launch=self.launches()[-1]
        self.assertEqual(launch[launch.index('--permission-mode')+1],'manual')
        self.assertIn('--allowedTools=mcp__filmeditor',launch)
        self.assertNotIn('--dangerously-skip-permissions',launch)
        approval=self.claude.snapshot()['approvals'][0]
        self.assertEqual(approval['method'],'item/toolUse/requestApproval')
        self.assertEqual(approval['params']['reason'],'Bash: ls exports')
        self.claude.approve(approval['request_id'],False)
        wait_until(lambda:not self.claude.busy)
        self.assertIn('Bash deny',json.dumps(self.claude.snapshot()['events']))
        with self.assertRaises(ValueError): self.claude.approve(approval['request_id'],True)
        self.claude.configure('auto-review')
        self.claude.start('Auto'); wait_until(lambda:not self.claude.busy)
        launch=self.launches()[-1]
        self.assertEqual(launch[launch.index('--permission-mode')+1],'auto')

    def test_ask_user_question_round_trips_answers(self):
        self.claude.start('ASK me'); wait_until(lambda:self.claude.snapshot()['approvals'])
        approval=self.claude.snapshot()['approvals'][0]
        self.assertEqual(approval['method'],'tool/requestUserInput')
        question=approval['params']['questions'][0]
        self.assertEqual(question['options'],[{'label':'9:16'},{'label':'16:9'}])
        self.claude.approve(approval['request_id'],True,{question['id']:{'answers':['9:16']}})
        wait_until(lambda:not self.claude.busy)
        self.assertIn('Which aspect ratio?',json.dumps(self.claude.snapshot()['events']))
        self.assertIn('9:16',[e for e in self.claude.snapshot()['events'] if e['kind']=='message'][-1]['data']['text'])

    def test_stop_interrupts_the_active_turn(self):
        self.claude.start('SLOW work')
        self.assertTrue(self.claude.busy)
        self.assertEqual(self.claude.stop(),{'interrupted':True})
        wait_until(lambda:not self.claude.busy)
        self.assertEqual(self.claude.snapshot()['events'][-1]['data'],{'status':'interrupted','error':None})

    def test_failed_turn_and_unavailable_tools_are_reported(self):
        with mock.patch.dict(os.environ,{'FILM_FIXTURE_CLAUDE_MCP':'failed'}):
            self.claude.start('FAIL now'); wait_until(lambda:not self.claude.busy)
        events=self.claude.snapshot()['events']
        self.assertTrue(any(e['kind']=='notice' and 'FilmEditor tools are unavailable' in e['data']['text'] for e in events))
        self.assertEqual(events[-1]['data'],{'status':'failed','error':'Fixture failure'})

    def test_images_are_inlined_and_validated(self):
        asset=self.ws.ingest(io.BytesIO(PNG),len(PNG),'still.png','reference')
        self.claude.start('Use this',[asset['id']]); wait_until(lambda:not self.claude.busy)
        self.assertEqual(self.claude.snapshot()['events'][0]['data']['images'],[asset['id']])
        with self.assertRaises(ValueError): self.claude.start(' ')
        with self.assertRaises(ValueError): self.claude.start('x',['a']*9)

    def test_busy_turn_blocks_chat_changes(self):
        self.claude.start('SLOW work')
        with self.assertRaisesRegex(ValueError,'Claude turn'): self.claude.create_chat('Nope')
        self.claude.stop(); wait_until(lambda:not self.claude.busy)
        self.assertTrue(self.claude.create_chat('Now')['created'])


class ClaudeHelperTests(unittest.TestCase):
    def test_usage_breakdown_counts_cache_as_prompt(self):
        self.assertEqual(usage_breakdown({'input_tokens':1,'cache_read_input_tokens':2,'cache_creation_input_tokens':3,'output_tokens':4}),
            {'totalTokens':10,'inputTokens':6,'cachedInputTokens':2,'cacheWriteInputTokens':3,'outputTokens':4,'reasoningOutputTokens':None})
        self.assertIsNone(usage_breakdown(None))

    def test_tool_summary_prefers_meaningful_fields(self):
        self.assertEqual(tool_summary('Bash',{'command':'echo hi'}),'echo hi')
        self.assertEqual(tool_summary('Edit',{'file_path':'/tmp/a'}),'/tmp/a')
        self.assertTrue(tool_summary('X',{'big':'y'*900}).endswith('…'))


if __name__=='__main__':
    unittest.main()
