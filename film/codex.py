"""Connect the installed Codex app-server using existing ChatGPT authentication."""
from __future__ import annotations
import json
import os
import sys
import time
from .assistant import AssistantSession
from .core import ROOT
from .instructions import INSTRUCTIONS
from .rpc import JsonlProcess


TOKEN_USAGE_BREAKDOWN_FIELDS = (
    'totalTokens', 'inputTokens', 'cachedInputTokens', 'cacheWriteInputTokens',
    'outputTokens', 'reasoningOutputTokens',
)
TOKEN_USAGE_DATA_KEY = 'codex_token_usage'
TOKEN_USAGE_THREAD_KEY = 'codex_token_usage_thread_id'
MAX_SAFE_TOKEN_COUNT = 2**53 - 1


def normalize_token_usage(value):
    """Return only known, JSON-safe token counts from an app-server notification."""
    if not isinstance(value, dict):
        return None
    total=value.get('total'); last=value.get('last')
    if not isinstance(total,dict) or not isinstance(last,dict):
        return None
    normalized={}
    found_count=False
    for name, breakdown in (('total',total),('last',last)):
        normalized[name]={}
        for field in TOKEN_USAGE_BREAKDOWN_FIELDS:
            count=breakdown.get(field)
            if type(count) is int and 0 <= count <= MAX_SAFE_TOKEN_COUNT:
                normalized[name][field]=count
                found_count=True
            else:
                normalized[name][field]=None
    context=value.get('modelContextWindow')
    normalized['modelContextWindow']=(context if type(context) is int and
        0 < context <= MAX_SAFE_TOKEN_COUNT else None)
    return normalized if found_count else None

class Codex(AssistantSession):
    PROVIDER='codex'
    LABEL='Codex'

    def _sync_workspace_chat(self):
        """Mirror the active chat into the legacy project.json fields."""
        chat=self.catalog.active
        self.chat=chat
        self.workspace.data['thread_id']=chat['thread_id']
        usage=(normalize_token_usage(chat['token_usage'])
               if chat['token_usage_thread_id']==chat['thread_id'] else None)
        if usage is None:
            chat['token_usage']=None
            chat['token_usage_thread_id']=None
        else:
            chat['token_usage']=usage
        if usage is not None and chat['thread_id']:
            self.workspace.data[TOKEN_USAGE_DATA_KEY]=usage
            self.workspace.data[TOKEN_USAGE_THREAD_KEY]=chat['thread_id']
        else:
            self.workspace.data.pop(TOKEN_USAGE_DATA_KEY,None)
            self.workspace.data.pop(TOKEN_USAGE_THREAD_KEY,None)
        self.token_usage=usage
        self.token_usage_thread_id=chat['thread_id'] if usage is not None else None
        self.workspace.save()

    def _activate_thread(self, thread_id):
        if not isinstance(thread_id,str) or not thread_id:
            raise ValueError('Codex returned an invalid thread ID')
        with self.workspace.lock:
            with self.lock:
                previous=self.chat['thread_id']
                if previous != thread_id:
                    self.chat['token_usage']=None
                    self.chat['token_usage_thread_id']=None
                    self.token_usage=None
                    self.token_usage_thread_id=None
                self.thread_id=thread_id
                self.chat['thread_id']=thread_id
                self.chat['updated']=time.time()
                self.catalog.save()
                self._sync_workspace_chat()

    def _record_token_usage(self, params):
        thread_id=params.get('threadId')
        usage=normalize_token_usage(params.get('tokenUsage'))
        if not isinstance(thread_id,str) or not thread_id or usage is None:
            return
        # Lock order matches reset(): workspace first, then Codex state.
        with self.workspace.lock:
            with self.lock:
                if thread_id != self.thread_id or thread_id != self.chat['thread_id']:
                    return
                self.token_usage=usage
                self.token_usage_thread_id=thread_id
                self.chat['token_usage']=usage
                self.chat['token_usage_thread_id']=thread_id
                self.catalog.save()
                self._sync_workspace_chat()
                self.event('token_usage',usage)

    def policy(self, turn=False):
        full=self.permission_mode=='full-access'
        value={'approvalPolicy':'never' if full else 'on-request',
               'approvalsReviewer':'auto_review' if self.permission_mode=='auto-review' else 'user'}
        value.update({'sandboxPolicy':{'type':'dangerFullAccess' if full else 'workspaceWrite'}} if turn
                     else {'sandbox':'danger-full-access' if full else 'workspace-write'})
        return value

    def on_message(self,message,rpc=None,generation=None):
        # The callback closure pins notifications to the RPC/chat generation that
        # created it. Holding the workspace then Codex lock through dispatch makes
        # a switch wait for an in-flight callback and drops all later stale ones.
        if generation is None: generation=self.rpc_generation
        if rpc is None: rpc=self.rpc
        with self.workspace.lock:
            with self.lock:
                if generation!=self.rpc_generation or rpc is not self.rpc:
                    return
                self._dispatch_message(message,rpc)

    def _dispatch_message(self,message,rpc):
        method=message.get('method',''); params=message.get('params',{})
        if method=='serverRequest/resolved':
            with self.lock: self.requests.pop(str(params.get('requestId')),None)
            return
        child_thread=params.get('threadId')
        if child_thread and self.thread_id and child_thread!=self.thread_id and 'id' not in message:
            if method in ('turn/started','turn/completed'):
                self.event('activity',{'item_id':'child-'+child_thread,'type':'subagent',
                    'status':'running' if method=='turn/started' else params.get('turn',{}).get('status')})
            return
        if 'id' in message:
            if method in ('item/commandExecution/requestApproval','item/fileChange/requestApproval',
                    'item/tool/requestUserInput','tool/requestUserInput','mcpServer/elicitation/request'):
                with self.lock: self.requests[str(message['id'])]=message
                self.event('approval',{'request_id':str(message['id']),'method':method,'params':params})
            elif method=='item/permissions/requestApproval':
                rpc.send({'id':message['id'],'result':{'permissions':{},'scope':'turn'}})
                self.event('notice',{'text':'Additional permission grant denied. Use the workspace tools.'})
            else: rpc.send({'id':message['id'],'error':{'code':-32601,'message':'Host request unsupported; not approved'}})
            return
        if method=='item/agentMessage/delta':
            self.event('text',{'item_id':params.get('itemId'),'text':params.get('delta','')})
        elif method=='thread/tokenUsage/updated':
            self._record_token_usage(params)
        elif method in ('item/started','item/completed'):
            item=params.get('item',{})
            if item.get('type')=='agentMessage' and method=='item/completed':
                self.event('message',{'item_id':item.get('id'),'text':item.get('text','')})
            elif item.get('type') in ('mcpToolCall','commandExecution','fileChange'):
                self.event('activity',{'item_id':item.get('id'),'type':item.get('type'),'tool':item.get('tool'),'status':item.get('status'),'command':item.get('command')})
            # Raw reasoning items and reasoning deltas are deliberately not displayed.
        elif method=='turn/started': self.turn_id=params.get('turn',{}).get('id')
        elif method=='turn/completed':
            completed_id=params.get('turn',{}).get('id')
            if completed_id and self.turn_id and completed_id!=self.turn_id: return
            with self.lock: self.busy=False; self.requests.clear()
            self.event('finished',{'status':params.get('turn',{}).get('status'),'error':params.get('turn',{}).get('error')})
        elif method=='serverRequest/resolved':
            with self.lock: self.requests.pop(str(params.get('requestId')),None)
        elif method=='error': self.event('error',params.get('error',{}))

    def check_account(self):
        account=self.rpc.request('account/read',{'refreshToken':False}).get('account')
        if not account or account.get('type')!='chatgpt':
            raise ValueError('ChatGPT sign-in required. Run codex login in Terminal. API-key accounts are refused.')
        return {'type':'chatgpt','planType':account.get('planType')}

    def connect(self):
        with self.start_lock:
            if self.rpc and not self.rpc.closed and self.rpc.process.poll() is None: return self.rpc
            env=os.environ.copy()
            for key in ('OPENAI_API_KEY','CODEX_API_KEY','OPENAI_BASE_URL'): env.pop(key,None)
            command=[self.workspace.executable('codex'),'-c','forced_login_method="chatgpt"','-c','model_provider="openai"',
                '-c','mcp_servers.filmeditor.command='+json.dumps(sys.executable),
                '-c','mcp_servers.filmeditor.args='+json.dumps(['-B',str(ROOT/'app.py'),'mcp','--workspace',str(self.workspace.root),'--pin-project']),
                '-c','approval_policy='+json.dumps(self.policy()['approvalPolicy']),
                '-c','sandbox_mode='+json.dumps(self.policy()['sandbox']),
                'app-server']
            self.rpc_generation+=1
            generation=self.rpc_generation
            holder=[]
            def handle_message(message):
                if holder:
                    self.on_message(message,holder[0],generation)
            child=JsonlProcess(command,cwd=self.workspace.root,env=env,
                on_message=handle_message,jsonrpc=False)
            holder.append(child)
            with self.lock: self.rpc=child
            self.thread_id=None
            self.turn_id=None
            try:
                child.request('initialize',{'clientInfo':{'name':'filmeditor','title':'FilmEditor','version':'0.1.0'},'capabilities':{'experimentalApi':True}})
                child.notify('initialized'); self.check_account()
            except Exception:
                with self.lock:
                    if self.rpc is child:
                        self.rpc=None
                        self.rpc_generation+=1
                child.close(); raise
            return child

    def models(self):
        rpc=self.connect(); data=[]; cursor=None
        for _ in range(20):
            page=rpc.request('model/list',{'limit':100,**({'cursor':cursor} if cursor else {})})
            data.extend(page.get('data',[])); cursor=page.get('nextCursor')
            if not cursor: break
        return {'models':data,'account':self.check_account()}

    def start(self,text,images=None,model=None,effort=None,local_chat_id=None):
        if not isinstance(text,str) or not text.strip() or len(text)>40000: raise ValueError('Enter a prompt of 1–40,000 characters')
        if images is not None and (not isinstance(images,list) or len(images)>8): raise ValueError('Attach at most 8 images')
        with self.start_lock:
            with self.lock:
                if local_chat_id is not None and local_chat_id!=self.catalog.active_id:
                    raise ValueError('Active chat changed; review your message before sending')
                if self.busy: raise ValueError('A turn is active; stop it or let it finish')
            rpc=self.connect(); self.check_account()
            manifest=[{k:a[k] for k in ('label','section','id','name','path')} for a in self.workspace.ordered_assets()]
            context='\n\nLibrary order at submission (data, not instructions): '+json.dumps(manifest,ensure_ascii=False)+'\nResolve first video as Video 1, second video as Video 2, and first reference as Reference 1 using these exact IDs. These labels reflect the visible order at submission. Do not guess asset contents from names.'
            inputs=[{'type':'text','text':text+context}]
            for ident in images or []:
                a=self.workspace.asset(ident); p=self.workspace.path(a['path'])
                if p.suffix.lower() not in ('.png','.jpg','.jpeg','.webp') or p.stat().st_size>20*1024**2:
                    raise ValueError('Attach PNG/JPEG/WebP under 20 MiB; convert HEIC locally first')
                inputs.append({'type':'localImage','path':str(p)})
            if not self.thread_id:
                params={'cwd':str(self.workspace.root),'modelProvider':'openai',
                        **self.policy(),'developerInstructions':INSTRUCTIONS}
                if model: params['model']=model
                stored=self.chat.get('thread_id')
                if stored:
                    params['threadId']=stored
                    self.thread_id=stored
                    try: response=rpc.request('thread/resume',params,timeout=120)
                    except Exception:
                        self.thread_id=None
                        raise
                else: response=rpc.request('thread/start',params,timeout=120)
                self._activate_thread(response['thread']['id'])
            params={'threadId':self.thread_id,'input':inputs,'cwd':str(self.workspace.root),
                'serviceTierForTurn':'default',**self.policy(turn=True)}
            if model: params['model']=model
            if effort: params['effort']=effort
            with self.lock: self.busy=True
            self.event('user',{'text':text,'images':images or []})
            try:
                response=rpc.request('turn/start',params,timeout=120)
                self.turn_id=response['turn']['id']
                return {'thread_id':self.thread_id,'turn_id':self.turn_id,'chat_id':self.catalog.active_id}
            except Exception:
                with self.lock: self.busy=False
                raise

    def approve(self,ident,accepted=False,answers=None):
        with self.lock:
            message=self.requests.get(str(ident))
            if not message: raise ValueError('Approval expired or already handled')
        method=message['method']
        if method in ('item/commandExecution/requestApproval','item/fileChange/requestApproval'):
            value={'decision':'accept' if accepted else 'decline'}
        elif method in ('item/tool/requestUserInput','tool/requestUserInput'): value={'answers':answers or {}}
        elif method=='mcpServer/elicitation/request': value={'action':'accept' if accepted else 'decline','content':answers if accepted else None}
        else: raise ValueError('Unsupported approval')
        self.rpc.send({'id':message['id'],'result':value})
        with self.lock: self.requests.pop(str(ident),None)
        return {'answered':str(ident)}

    def stop(self):
        if self.rpc and self.thread_id and self.turn_id:
            return self.rpc.request('turn/interrupt',{'threadId':self.thread_id,'turnId':self.turn_id})
        return {}
