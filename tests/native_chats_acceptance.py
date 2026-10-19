"""Opt-in native chat-management acceptance on a temporary project; no model calls."""
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from film.desktop import Desktop


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, default=(ROOT/'build/FilmEditor.app' if (ROOT/'build/FilmEditor.app').exists() else Path.home()/'Applications/FilmEditor.app'))
    args = parser.parse_args()
    reports = ROOT/'reports/maintenance/native-chats'/uuid.uuid4().hex[:12]
    reports.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='filmeditor-native-chats-') as temp:
        folder = Path(temp)
        library = folder/'workspace'
        desktop = Desktop(library)
        try:
            entry = desktop.owner.library.create('Chat acceptance', width=1280, height=720, fps_num=30, fps_den=1)
        finally:
            desktop.close()
        project = library/'projects'/entry['id']
        catalog = project/'.film/chats.json'
        catalog.unlink(missing_ok=True)  # Owned fixture: exercise migration on native startup.
        statefile = project/'project.json'
        state = json.loads(statefile.read_text())
        usage = {'total': {'totalTokens': 1240}, 'last': {'totalTokens': 340}, 'modelContextWindow': 10000}
        state.update(thread_id='fixture-native-legacy-thread', codex_token_usage=usage,
                     codex_token_usage_thread_id='fixture-native-legacy-thread')
        statefile.write_text(json.dumps(state))
        legacy = [{'id': 1, 'kind': 'user', 'data': {'text': 'Legacy chat question'}},
                  {'id': 2, 'kind': 'message', 'data': {'item_id': 'fixture-message', 'text': 'Preserved legacy response'}}]
        (project/'.film/chat.json').write_text(json.dumps(legacy))
        baseline_revision = state['active_project']
        baseline_timeline = (project/baseline_revision).read_bytes()

        def launch(script, name):
            report = reports/(name+'.json')
            report.unlink(missing_ok=True)
            process = subprocess.Popen([str(args.app/'Contents/MacOS/FilmEditor'), '--workspace', str(library),
                    '--project', entry['id'], '--smoke-script', str(script), '--smoke-report', str(report), '--smoke-exit'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=os.environ.copy())
            try:
                process.wait(timeout=100)
                value = json.loads(report.read_text())
                assert value['passed'], value
                assert not value['navigationErrors'], value
                return value
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=15)

        first = launch(ROOT/'tests/native_chats_smoke.js', 'manage')
        reopened = folder/'reopen.js'
        reopened.write_text('''(async()=>{const r={passed:false};try{
          const end=Date.now()+30000;while(!document.getElementById('messages').textContent.includes('Preserved legacy response')&&Date.now()<end)await new Promise(x=>setTimeout(x,100));
          const chats=await api('/api/codex/chats');
          if(chats.chats.length!==2||chats.chats.filter(c=>c.archived).length!==1)throw new Error('Catalog did not persist');
          if(!document.getElementById('messages').textContent.includes('Preserved legacy response'))throw new Error('History lost on reopen');
          if(!document.getElementById('token-meter').textContent.includes('1,240'))throw new Error('Usage lost on reopen');
          document.getElementById('chat-manager').open=true;r.passed=true;r.chat_count=chats.chats.length;
        }catch(e){r.error=e.message;}window.webkit.messageHandlers.film.postMessage({id:'smoke',action:'smokeComplete',body:r});})();''')
        second = launch(reopened, 'reopen')
        assert (project/baseline_revision).read_bytes()==baseline_timeline
        assert not list(library.rglob('connection.json'))
        result = {'passed': True, 'native_manage': first, 'native_reopen': second,
                  'shared_timeline_unchanged': True, 'no_media_or_model_calls': True,
                  'temporary_project_removed': True}
    subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(args.app)], check=True, capture_output=True)
    result['signature_valid'] = True
    (reports/'acceptance.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result, indent=2))


if __name__=='__main__':
    main()
