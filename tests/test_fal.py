"""fal.ai analysis client: key handling, fixed-host queue protocol and spend ceiling (fixtures, no network)."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film import fal
from film.fal import Fal, FalError, APP, ENDPOINT

RID='019e18d8-8c36-7bc1-aa77-2bc2f70268c6'
KEY='abcd1234-test:0123456789abcdef'
IMAGE='data:image/jpeg;base64,'+'A'*64


class Response:
    def __init__(self,status,body=b'',headers=None):
        self.status=status;self.body=body if isinstance(body,bytes) else json.dumps(body).encode();self.headers=headers or {}
    def getheader(self,name,default=None):return self.headers.get(name,default)
    def read1(self,n):
        chunk,self.body=self.body[:n],self.body[n:];return chunk
    def close(self):pass


class Server:
    """Scripted fal queue: records every request made through a pinned connection."""
    def __init__(self,script):
        self.script=list(script);self.calls=[]
    def factory(self,host,addresses,timeout):
        server=self
        class Connection:
            connected_socket=None;retain_socket=True
            def request(self,method,path,body=None,headers=None):
                server.calls.append({'host':host,'method':method,'path':path,'body':json.loads(body) if body else None,'headers':headers})
            def getresponse(self):return server.script.pop(0)
            def close(self):pass
        return Connection()


def dns(host,*args,**kwargs):return [(socket.AF_INET,socket.SOCK_STREAM,6,'',('34.1.2.3',443))]


class FalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'FILM_FAL_TEST':'1','FILM_FAL_STATE':str(Path(self.tmp.name)/'fal.json')})
        self.env.start();fal._TEST_KEY=KEY;fal.INFLIGHT.clear()
        self.fal=Fal()
    def tearDown(self):
        self.env.stop();fal._TEST_KEY=None;self.tmp.cleanup()

    def run_script(self,script,**kwargs):
        server=Server(script)
        with patch('film.music.socket.getaddrinfo',side_effect=dns),patch('film.fal._PinnedHTTPS',side_effect=server.factory),patch('film.fal.POLL_SECONDS',0):
            try: return server,self.fal.vision('Find moments',[IMAGE,IMAGE],system_prompt='json',**kwargs)
            except FalError as exc: return server,exc

    def test_queue_protocol_builds_urls_and_records_cost(self):
        server,value=self.run_script([
            Response(200,{'request_id':RID,'status_url':'https://evil.example/steal','response_url':'https://evil.example/r'}),
            Response(202,{'status':'IN_QUEUE','queue_position':1}),
            Response(200,{'status':'COMPLETED'}),
            Response(200,{'output':'{"moments":[]}','usage':{'cost':0.0031,'total_tokens':900}})])
        self.assertEqual(value['output'],'{"moments":[]}');self.assertEqual(value['charged_usd'],0.0031)
        self.assertEqual({c['host'] for c in server.calls},{'queue.fal.run'})
        self.assertEqual([c['path'] for c in server.calls],['/'+ENDPOINT,f'/{APP}/requests/{RID}/status',f'/{APP}/requests/{RID}/status',f'/{APP}/requests/{RID}'])
        post=server.calls[0]
        self.assertEqual(post['headers']['Authorization'],'Key '+KEY);self.assertEqual(post['headers']['X-Fal-Store-IO'],'0')
        self.assertIs(post['body']['enable_web_search'],False);self.assertIs(post['body']['reasoning'],False)
        self.assertEqual(post['body']['image_urls'],[IMAGE,IMAGE])
        self.assertAlmostEqual(self.fal.settings()['spent_today_usd'],0.0031)
        self.assertNotIn(KEY,json.dumps(self.fal.settings()))

    def test_result_falls_back_to_response_path(self):
        server,value=self.run_script([Response(200,{'request_id':RID}),Response(200,{'status':'COMPLETED'}),
            Response(404,{'detail':'not here'}),Response(200,{'output':'ok','usage':{}})])
        self.assertEqual(server.calls[-1]['path'],f'/{APP}/requests/{RID}/response')
        self.assertEqual(value['charged_usd'],fal.RESERVE)   # Unknown cost is charged at the reserve.

    def test_redirect_bad_request_id_and_oversize_are_refused(self):
        for script in ([Response(302,b'',{'Location':'https://evil.example/'})],[Response(200,{'request_id':'../../etc'})],
                       [Response(200,b'x'*(fal.MAX_RESPONSE+10))]):
            with self.subTest(status=script[0].status):
                server,value=self.run_script(script)
                self.assertIsInstance(value,FalError);self.assertEqual(len(server.calls),1)
        # A refused redirect is an HTTP answer (free); an accepted POST without a usable answer may still run.
        self.assertAlmostEqual(self.fal.settings()['spent_today_usd'],2*fal.RESERVE)

    def test_errors_never_echo_the_key(self):
        server,value=self.run_script([Response(422,{'detail':'bad input Key '+KEY})])
        self.assertIsInstance(value,FalError);self.assertNotIn(KEY,str(value))
        server,value=self.run_script([Response(401,{'detail':'no'})])
        self.assertIn('rejected the API key',str(value))

    def test_daily_limit_blocks_before_any_request(self):
        self.fal.set_limit(0.01)
        server,value=self.run_script([])
        self.assertIsInstance(value,FalError);self.assertIn('Daily fal.ai limit',str(value));self.assertEqual(server.calls,[])
        for bad in (-1,101,True,'1',float('nan')):
            with self.subTest(bad=bad),self.assertRaises(FalError):self.fal.set_limit(bad)

    def test_cancel_and_failed_status(self):
        server,value=self.run_script([Response(200,{'request_id':RID}),Response(400,{'status':'ALREADY_COMPLETED'})],cancelled=lambda:True)
        self.assertIsInstance(value,FalError);self.assertEqual(server.calls[-1]['method'],'PUT')
        self.assertEqual(server.calls[-1]['path'],f'/{APP}/requests/{RID}/cancel')
        server,value=self.run_script([Response(200,{'request_id':RID}),Response(200,{'status':'COMPLETED','error':'model failed'})])
        self.assertIn('model failed',str(value))

    def test_resume_polls_without_resubmitting(self):
        server,value=self.run_script([Response(200,{'status':'COMPLETED'}),Response(200,{'output':'later','usage':{'cost':0.002}})],resume=RID)
        self.assertEqual(value['output'],'later');self.assertNotIn('POST',[c['method'] for c in server.calls])

    def test_quitting_leaves_request_resumable_and_uncharged(self):
        stopping=[False]
        self.fal.stopping=lambda:stopping[0]
        def quit_after_submit(rid):stopping[0]=True
        server=Server([Response(200,{'request_id':RID})])
        with patch('film.music.socket.getaddrinfo',side_effect=dns),patch('film.fal._PinnedHTTPS',side_effect=server.factory):
            with self.assertRaises(fal.FalInterrupted):
                self.fal.vision('p',[IMAGE],system_prompt='s',submitted=quit_after_submit)
        self.assertNotIn('PUT',[c['method'] for c in server.calls])           # Not cancelled at fal.
        self.assertEqual(self.fal.settings()['spent_today_usd'],0)           # Charged when collected.

    def test_resume_is_allowed_past_the_daily_limit(self):
        self.fal.set_limit(0)
        server,value=self.run_script([Response(200,{'status':'COMPLETED'}),Response(200,{'output':'x','usage':{'cost':0.01}})],resume=RID)
        self.assertEqual(value['output'],'x');self.assertAlmostEqual(self.fal.settings()['spent_today_usd'],0.01)

    def test_lost_submit_response_is_charged_at_the_reserve(self):
        class Lost(Response):
            def read1(self,n):raise OSError('connection reset')
        server,value=self.run_script([Lost(200)])
        self.assertIsInstance(value,FalError);self.assertAlmostEqual(self.fal.settings()['spent_today_usd'],fal.RESERVE)

    def test_cancel_during_status_read_sends_cancel(self):
        flag=[False]
        class Slow(Response):
            def read1(self,n):flag[0]=True;return super().read1(n)
        server,value=self.run_script([Response(200,{'request_id':RID}),Slow(202,{'status':'IN_QUEUE'}),Response(202,{'status':'CANCELLATION_REQUESTED'})],
                                     cancelled=lambda:flag[0])
        self.assertIsInstance(value,FalError);self.assertEqual(server.calls[-1]['method'],'PUT')

    def test_invalid_inputs(self):
        for kwargs in ({'model':'bad model'},):
            with self.assertRaises(FalError):self.fal.vision('p',[IMAGE],system_prompt='s',**kwargs)
        with self.assertRaises(FalError):self.fal.vision('p',[],system_prompt='s')
        with self.assertRaises(FalError):self.fal.vision('p',['data:text/html;base64,AA'],system_prompt='s')
        with self.assertRaises(FalError):self.fal.vision('p',[IMAGE]*17,system_prompt='s')

    def test_native_settings_actions(self):
        self.assertTrue(self.fal.native({'action':'get'})['configured'])
        self.fal.native({'action':'clear'});self.assertFalse(self.fal.settings()['configured'])
        self.fal.native({'action':'set','key':KEY});self.assertTrue(self.fal.settings()['configured'])
        with self.assertRaises(FalError):self.fal.native({'action':'export'})


class KeychainTests(unittest.TestCase):
    def test_key_goes_through_stdin_and_newlines_are_rejected(self):
        calls=[];streams=[]
        def run(argv,input=None,stdin=None,capture_output=None,timeout=None):
            calls.append((argv,input));streams.append((input,stdin))
            out=(KEY+'\n').encode() if 'find-generic-password' in argv else b''
            return subprocess.CompletedProcess(argv,0,out,b'')
        with patch.dict(os.environ,{'FILM_FAL_TEST':'0'}),patch('film.fal.subprocess.run',side_effect=run),\
             patch.dict(os.environ,{'FILM_FAL_STATE':str(Path(tempfile.mkdtemp())/'fal.json')}):
            f=Fal();f.set_key(KEY)
            add=[c for c in calls if c[0]==['/usr/bin/security','-i']][0]
            self.assertNotIn(KEY,' '.join(add[0]));self.assertIn(KEY.encode(),add[1]);self.assertEqual(add[1].count(b'\n'),1)
            self.assertTrue(all(KEY not in ' '.join(argv) for argv,_ in calls))
            # Calls without input must not inherit the native app's stdio IPC pipe.
            self.assertTrue(all(stdin is subprocess.DEVNULL if input is None else stdin is None for input,stdin in streams))
            for bad in (KEY+'\nadd-generic-password -s x -a y -w z','short','has space in it 1234567890','quote"1234567890abcdef'):
                with self.subTest(bad=bad[:12]),self.assertRaises(FalError):f.set_key(bad)

    def test_environment_key_is_stripped_before_children_start(self):
        code="import os,film.core,film.fal as f;print('FILM_FAL_KEY' in os.environ, f._TEST_KEY is not None)"
        out=subprocess.run([sys.executable,'-B','-c',code],cwd=str(Path(__file__).resolve().parents[1]),
            env=dict(os.environ,FILM_FAL_KEY=KEY),capture_output=True,text=True,timeout=60)
        self.assertEqual(out.stdout.split(),['False','True'],out.stderr)

    def test_key_settings_are_not_reachable_from_tool_calls(self):
        from film.desktop import Desktop
        tmp=tempfile.TemporaryDirectory()
        with patch.dict(os.environ,{'FILM_SHOTCUT_MCP':str(Path(__file__).with_name('fixture_engine.py').resolve())}):
            desktop=Desktop(Path(tmp.name)/'library')
            try:
                owner=desktop.owner
                with self.assertRaises(PermissionError):
                    desktop.dispatch({'project':'legacy','token':owner.token,'operation':'falKey','body':{'action':'get'}})
                with self.assertRaises(Exception):
                    owner.workspace.call('falKey',{'action':'set','key':KEY})
                tools={t['name'] for t in owner.workspace.tools()}
                self.assertIn('film_fal_status',tools);self.assertFalse({n for n in tools if 'fal' in n and n!='film_fal_status'})
            finally: desktop.close();tmp.cleanup()


if __name__=='__main__':unittest.main()
