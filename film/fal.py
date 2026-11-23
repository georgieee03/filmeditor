"""fal.ai queue client for frame analysis only (no generation).

Protocol, as used by ArtCraft's fal_client and documented by fal: POST
https://queue.fal.run/{endpoint} with ``Authorization: Key <key>``, then poll the
request status and fetch the result. Status, result and cancel URLs are built from
the fixed app id and a validated request id; URLs returned by the service are never
followed or stored. The key lives in the user's login Keychain. An item created by
/usr/bin/security is readable by any process running as this user, including a
full-access agent, so keeping it out of tool results prevents accidental disclosure
but is not a security boundary.
"""
from __future__ import annotations
import contextlib
import datetime
import fcntl
import http.client
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

from .music import _https_address, _PinnedHTTPS

HOST='queue.fal.run'
APP='openrouter/router'
ENDPOINT='openrouter/router/vision'
SERVICE='FilmEditor-fal.ai'
ACCOUNT='api_key'
SECURITY='/usr/bin/security'
DEFAULT_MODEL='google/gemini-2.5-flash'
MODELS=['google/gemini-2.5-flash','google/gemini-2.5-pro','anthropic/claude-sonnet-4.5','openai/gpt-5-mini']
DEFAULT_LIMIT=1.00
RESERVE=0.05          # Held against the daily ceiling while a request's cost is unknown.
MAX_IMAGES=16
MAX_IMAGE_BYTES=12*1024**2
MAX_RESPONSE=2*1024**2
POLL_SECONDS=2
DEADLINE=300
KEY=re.compile(r'[A-Za-z0-9_:.\-]{16,256}')
REQUEST=re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
MODEL=re.compile(r'[a-z0-9][a-z0-9._-]{0,63}/[a-z0-9][a-z0-9._:-]{0,95}')
SLOTS=threading.BoundedSemaphore(2)   # Process-wide: every library workspace shares it.
STATE_LOCK=threading.RLock()
INFLIGHT={}            # token -> held USD, shared by every Fal instance
# A test key is honored only with FILM_FAL_TEST=1. Remove it from the environment at
# import so agent, engine and renderer children never inherit it.
_TEST_KEY=os.environ.pop('FILM_FAL_KEY',None)


class FalError(ValueError):
    http_status=None


class FalInterrupted(FalError):
    """FilmEditor is quitting; a submitted request stays resumable and is not cancelled."""


def state_path():
    return Path(os.environ.get('FILM_FAL_STATE','~/Library/Application Support/FilmEditor/fal.json')).expanduser()


@contextlib.contextmanager
def _state_lock():
    """Serialize spend bookkeeping across threads and FilmEditor processes."""
    with STATE_LOCK:
        path=state_path(); path.parent.mkdir(parents=True,exist_ok=True)
        with open(path.with_name(path.name+'.lock'),'a') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(handle,fcntl.LOCK_UN)


def _today():
    return datetime.date.today().isoformat()


def _clean(text,limit=400):
    """Service text is untrusted: no control characters, bounded, never the key."""
    text=re.sub(r'[\x00-\x1f\x7f]+',' ',str(text))
    return re.sub(r'Key\s+\S+','Key [redacted]',text)[:limit]


class Fal:
    def __init__(self,stopping=lambda:False):
        self.stopping=stopping
        self.inflight=INFLIGHT

    # Keychain ------------------------------------------------------------------
    def _security(self,args=(),stdin=None):
        # Without input, never let `security` inherit the native app's stdio IPC pipe.
        stream={'input':stdin} if stdin is not None else {'stdin':subprocess.DEVNULL}
        try: return subprocess.run([SECURITY,*args],**stream,capture_output=True,timeout=15)
        except (OSError,subprocess.TimeoutExpired) as exc: raise FalError('macOS Keychain is unavailable') from exc

    def key(self):
        if os.environ.get('FILM_FAL_TEST')=='1': return _TEST_KEY
        r=self._security(['find-generic-password','-s',SERVICE,'-a',ACCOUNT,'-w'])
        value=r.stdout.decode(errors='replace').strip() if r.returncode==0 else ''
        return value if KEY.fullmatch(value) else None

    def set_key(self,value):
        if not isinstance(value,str) or not KEY.fullmatch(value.strip()):
            raise FalError('That does not look like a fal.ai API key')
        value=value.strip()
        if os.environ.get('FILM_FAL_TEST')=='1':
            global _TEST_KEY; _TEST_KEY=value; return self.settings()
        # `security -i` reads the command from stdin, so the key never appears in argv.
        # The pattern above excludes whitespace, quotes and newlines, so it is one token.
        self._security(['-i'],f'add-generic-password -U -s {SERVICE} -a {ACCOUNT} -w {value}\n'.encode())
        if self.key()!=value: raise FalError('The key could not be saved to the Keychain')
        return self.settings()

    def clear_key(self):
        if os.environ.get('FILM_FAL_TEST')=='1':
            global _TEST_KEY; _TEST_KEY=None; return self.settings()
        self._security(['delete-generic-password','-s',SERVICE,'-a',ACCOUNT])
        return self.settings()

    # Settings and spend -----------------------------------------------------------
    def _load(self):
        try: data=json.loads(state_path().read_text())
        except (OSError,ValueError): data={}
        if not isinstance(data,dict): data={}
        limit=data.get('daily_limit_usd')
        if isinstance(limit,bool) or not isinstance(limit,(int,float)) or not 0<=limit<=100: data['daily_limit_usd']=DEFAULT_LIMIT
        spend=data.get('spend') if isinstance(data.get('spend'),dict) else {}
        data['spend']={k:float(v) for k,v in spend.items() if re.fullmatch(r'\d{4}-\d\d-\d\d',k) and isinstance(v,(int,float)) and math.isfinite(v)}
        return data

    def _save(self,data):
        from .core import atomic
        data['spend']=dict(sorted(data['spend'].items())[-31:])
        atomic(state_path(),json.dumps(data,indent=2).encode())

    def settings(self):
        with _state_lock():
            data=self._load(); spent=data['spend'].get(_today(),0.0)
            held=sum(self.inflight.values())
        return {'configured':bool(self.key()),'daily_limit_usd':data['daily_limit_usd'],'spent_today_usd':round(spent,4),
                'held_usd':round(held,4),'endpoint':ENDPOINT,'models':MODELS,'default_model':DEFAULT_MODEL,
                'privacy':'Frames go to fal.ai, then OpenRouter, then the chosen model vendor. FilmEditor asks fal not to keep '
                          'request history (X-Fal-Store-IO: 0); OpenRouter and vendor retention are not documented by fal.'}

    def set_limit(self,value):
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not 0<=value<=100:
            raise FalError('Daily limit must be between $0 and $100')
        with _state_lock():
            data=self._load(); data['daily_limit_usd']=round(float(value),2); self._save(data)
        return self.settings()

    def native(self,body):
        """Trusted app transport only (Desktop.dispatch operation falKey)."""
        action=(body or {}).get('action')
        if action=='get': return self.settings()
        if action=='set': return self.set_key(body.get('key'))
        if action=='clear': return self.clear_key()
        if action=='limit': return self.set_limit(body.get('daily_limit_usd'))
        raise FalError('Unknown fal.ai setting')

    def _reserve(self,token,enforce=True):
        with _state_lock():
            data=self._load()
            if enforce and data['spend'].get(_today(),0.0)+sum(self.inflight.values())+RESERVE>data['daily_limit_usd']+1e-9:
                raise FalError(f"Daily fal.ai limit (${data['daily_limit_usd']:.2f}) reached. Raise it in Moments settings.")
            self.inflight[token]=RESERVE

    def _settle(self,token,cost):
        with _state_lock():
            held=self.inflight.pop(token,0)
            charged=cost if isinstance(cost,(int,float)) and not isinstance(cost,bool) and math.isfinite(cost) and 0<=cost<=100 else held
            if charged:
                data=self._load(); data['spend'][_today()]=data['spend'].get(_today(),0.0)+charged; self._save(data)
            return charged

    # HTTPS ----------------------------------------------------------------------
    def _http(self,method,path,body=None,*,ok=(200,),timeout=30,cancelled=lambda:False,sent=None):
        key=self.key()
        if not key: raise FalError('Add your fal.ai API key in Moments settings first')
        try: host,addresses,_=_https_address('https://'+HOST+path)
        except (OSError,ValueError) as exc: raise FalError('Cannot reach fal.ai: '+_clean(exc,120)) from exc
        if host!=HOST: raise FalError('Unexpected fal.ai host')
        deadline=time.monotonic()+timeout
        connection=_PinnedHTTPS(host,addresses,min(10,timeout))
        connection.deadline=deadline
        connection.cancelled=lambda:self.stopping() or cancelled()
        def expire():
            if connection.connected_socket is not None:
                try: connection.connected_socket.shutdown(socket.SHUT_RDWR)
                except OSError: pass
        timer=threading.Timer(timeout,expire); timer.daemon=True; timer.start()
        response=None
        headers={'Authorization':'Key '+key,'Accept':'application/json','User-Agent':'FilmEditor/0.2 (frame analysis)'}
        data=None
        if body is not None:
            data=json.dumps(body).encode(); headers['Content-Type']='application/json'; headers['X-Fal-Store-IO']='0'
        try:
            connection.request(method,path,body=data,headers=headers)
            if sent: sent()
            response=connection.getresponse()
            if 300<=response.status<400:
                error=FalError('fal.ai redirect refused'); error.http_status=response.status; raise error
            declared=response.getheader('Content-Length')
            if declared and (not declared.isdecimal() or int(declared)>MAX_RESPONSE): raise FalError('fal.ai response too large')
            raw=bytearray()
            while True:
                if time.monotonic()>=deadline or self.stopping() or cancelled(): raise FalError('fal.ai request timed out or was cancelled')
                chunk=response.read1(64*1024)
                if not chunk: break
                raw.extend(chunk)
                if len(raw)>MAX_RESPONSE: raise FalError('fal.ai response too large')
            try: value=json.loads(raw) if raw else {}
            except ValueError: value={}
            if response.status not in ok:
                detail=value.get('detail') if isinstance(value,dict) else None
                error=FalError('fal.ai rejected the API key' if response.status in (401,403) else
                    f'fal.ai returned HTTP {response.status}'+(': '+_clean(json.dumps(detail),300) if detail else ''))
                error.http_status=response.status
                raise error
            return response.status,value
        except (OSError,http.client.HTTPException) as exc:
            raise FalError('fal.ai network request failed: '+_clean(exc,160)) from exc
        finally:
            timer.cancel()
            if response is not None: response.close()
            connection.retain_socket=False
            connection.close()

    @staticmethod
    def _request_path(request_id,suffix=''):
        if not isinstance(request_id,str) or not REQUEST.fullmatch(request_id): raise FalError('Invalid fal.ai request id')
        return f'/{APP}/requests/{request_id}{suffix}'

    # Queue ----------------------------------------------------------------------
    def submit(self,payload,cancelled=lambda:False,sent=None):
        # Finish reading the submit response even if the user cancels meanwhile: without
        # the request id the started request could not be cancelled at fal.
        _,value=self._http('POST','/'+ENDPOINT,payload,ok=(200,201,202),sent=sent)
        request_id=value.get('request_id') if isinstance(value,dict) else None
        self._request_path(request_id)
        return request_id

    def wait(self,request_id,cancelled=lambda:False,deadline=DEADLINE):
        end=time.monotonic()+deadline
        def stop():
            if self.stopping(): raise FalInterrupted('FilmEditor is closing; the analysis resumes next launch')
            self.cancel(request_id); raise FalError('Analysis cancelled; fal.ai may still bill a request that had started')
        def get(path,ok):
            try: return self._http('GET',path,ok=ok,cancelled=cancelled)[1]
            except FalError as exc:
                if exc.http_status is None and (self.stopping() or cancelled()): stop()
                raise
        while True:
            if self.stopping() or cancelled(): stop()
            status=get(self._request_path(request_id,'/status'),(200,202))
            state=status.get('status') if isinstance(status,dict) else None
            if state=='COMPLETED':
                if status.get('error'): raise FalError('fal.ai analysis failed: '+_clean(status.get('error'),300))
                break
            if state not in ('IN_QUEUE','IN_PROGRESS'): raise FalError('Unexpected fal.ai status')
            if time.monotonic()>=end:
                self.cancel(request_id); raise FalError('fal.ai analysis timed out')
            for _ in range(POLL_SECONDS*5):
                if self.stopping() or cancelled(): break
                time.sleep(.2)
        try: value=get(self._request_path(request_id),(200,))
        except FalError as exc:
            if exc.http_status not in (404,405): raise
            value=get(self._request_path(request_id,'/response'),(200,))
        if not isinstance(value,dict) or not isinstance(value.get('output'),str): raise FalError('fal.ai returned no analysis text')
        usage=value.get('usage') if isinstance(value.get('usage'),dict) else {}
        cost=usage.get('cost')
        return {'request_id':request_id,'output':value['output'][:200000],
                'cost_usd':cost if isinstance(cost,(int,float)) and not isinstance(cost,bool) else None,
                'tokens':{k:usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens') if isinstance(usage.get(k),int)}}

    def cancel(self,request_id):
        # A user cancel is sent even while the read that noticed it is being abandoned.
        try: self._http('PUT',self._request_path(request_id,'/cancel'),ok=(200,202,400,404),timeout=15)
        except FalError: pass

    def vision(self,prompt,images,*,system_prompt,model=DEFAULT_MODEL,max_tokens=1500,cancelled=lambda:False,submitted=None,resume=None):
        """Blocking analysis. `submitted(request_id)` lets the caller persist the id;
        `resume` polls an already-submitted request instead of paying again."""
        if not isinstance(model,str) or not MODEL.fullmatch(model): raise FalError('Invalid model id')
        if resume is None and (not isinstance(images,list) or not 1<=len(images)<=MAX_IMAGES): raise FalError(f'Send 1–{MAX_IMAGES} frames per request')
        if resume is None and (sum(len(i) for i in images)>MAX_IMAGE_BYTES or not all(isinstance(i,str) and i.startswith('data:image/jpeg;base64,') for i in images)):
            raise FalError('Frames must be small JPEG data URIs')
        token=object()
        while not SLOTS.acquire(timeout=.2):
            if self.stopping(): raise FalInterrupted('FilmEditor is closing; the analysis resumes next launch')
            if cancelled(): raise FalError('Analysis cancelled while queued')
        try:
            # A resumed request was already paid for; the limit applies to new submissions.
            self._reserve(token,enforce=resume is None)
            outcome=None; request_id=resume; posted=[]; failure=None
            try:
                if request_id is None:
                    request_id=self.submit({'prompt':prompt,'model':model,'image_urls':images,'system_prompt':system_prompt,
                        'temperature':0.2,'max_tokens':max_tokens,'reasoning':False,'enable_web_search':False},cancelled,
                        sent=lambda:posted.append(True))
                    if submitted: submitted(request_id)
                outcome=self.wait(request_id,cancelled)
                return outcome
            except FalError as exc:
                failure=exc; raise
            finally:
                # Charge the reported cost; otherwise the reserve whenever fal may have run
                # the request (submitted, or sent with no HTTP answer). An interrupted request
                # is charged when it is collected after restart, and a refused one is free.
                cost=outcome.get('cost_usd') if outcome else None
                if cost is None:
                    if isinstance(failure,FalInterrupted): cost=0.0
                    elif request_id is not None or posted and getattr(failure,'http_status',None) is None: cost=RESERVE
                    else: cost=0.0
                charged=self._settle(token,cost)
                if outcome is not None: outcome['charged_usd']=charged
        finally: SLOTS.release()
