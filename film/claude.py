"""Run the installed Claude Code CLI as FilmEditor's embedded chat agent.

The CLI is started in print mode with stream-json input and output, the same
newline-delimited protocol the Claude Agent SDK uses. FilmEditor talks to it over
the bounded `JsonlProcess` transport, exposes its project tools through the
pinned `filmeditor` stdio MCP server, and normalizes the stream into the UI event
vocabulary (`user`, `text`, `message`, `activity`, `approval`, `notice`, `error`,
`finished`). Authentication is whatever the installed Claude Code already uses;
FilmEditor never reads, copies or stores Anthropic credentials.
"""
from __future__ import annotations
import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from .assistant import AssistantSession
from .codex import normalize_token_usage, MAX_SAFE_TOKEN_COUNT
from .core import ROOT
from .instructions import INSTRUCTIONS
from .rpc import JsonlProcess

CLAUDE_INSTRUCTIONS = '''You are running inside FilmEditor's embedded chat panel. FilmEditor's project and
engine tools come from the `filmeditor` MCP server; their full names carry the `mcp__filmeditor__`
prefix (for example mcp__filmeditor__film_assets). Prefer those tools over shell or file edits for
anything that touches the project, its timeline, media or renders. The working directory is the
active project workspace. Keep replies concise; the user reads them in a narrow side panel.
''' + INSTRUCTIONS

MCP_PREFIX = 'mcp__filmeditor__'
INLINE_IMAGE_LIMIT = 5 * 1024**2
IMAGE_TYPES = {'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp'}
# FilmEditor's scoped MCP tools are revision-checked, so the prompting modes
# still let them run; shell, file edits and web access follow the selected mode.
PERMISSION_ARGS = {
    'full-access': ['--permission-mode','bypassPermissions','--dangerously-skip-permissions'],
    'auto-review': ['--permission-mode','auto','--allowedTools='+MCP_PREFIX.rstrip('_')],
    'ask': ['--permission-mode','manual','--allowedTools='+MCP_PREFIX.rstrip('_')],
}
INTERRUPT_GRACE_SECONDS = 20


def _count(value):
    return value if type(value) is int and 0 <= value <= MAX_SAFE_TOKEN_COUNT else 0


def usage_breakdown(usage):
    """Map one Anthropic usage object onto the meter's token fields."""
    if not isinstance(usage, dict):
        return None
    cached=_count(usage.get('cache_read_input_tokens'))
    written=_count(usage.get('cache_creation_input_tokens'))
    prompt=_count(usage.get('input_tokens'))+cached+written
    output=_count(usage.get('output_tokens'))
    details=usage.get('output_tokens_details')
    thinking=details.get('thinking_tokens') if isinstance(details,dict) else None
    return {'totalTokens':prompt+output,'inputTokens':prompt,'cachedInputTokens':cached,
            'cacheWriteInputTokens':written,'outputTokens':output,
            'reasoningOutputTokens':thinking if type(thinking) is int and thinking>=0 else None}


def tool_label(name):
    if not isinstance(name,str): return 'tool'
    return name[len(MCP_PREFIX):] if name.startswith(MCP_PREFIX) else name


def tool_summary(name, value):
    """A short, human-readable description of a tool request for an approval card."""
    value=value if isinstance(value,dict) else {}
    for key in ('command','file_path','notebook_path','path','url','pattern','query','description'):
        if isinstance(value.get(key),str) and value[key].strip():
            return value[key].strip()[:600]
    text=json.dumps(value,ensure_ascii=False)
    return text if len(text)<=600 else text[:597]+'…'


def check_login(executable, env):
    """Return Claude Code's sign-in state without reading any credential."""
    try:
        result=subprocess.run([executable,'auth','status'],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=30,env=env)
        status=json.loads(result.stdout or '{}')
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise ValueError('Could not check Claude Code sign-in. Run claude auth status in Terminal.') from exc
    if not isinstance(status,dict) or status.get('loggedIn') is not True:
        raise ValueError('Claude sign-in required. Run claude auth login in Terminal, then reconnect.')
    return {'type':str(status.get('authMethod') or 'unknown'),'provider':str(status.get('apiProvider') or 'unknown')}


class Claude(AssistantSession):
    PROVIDER='claude'
    LABEL='Claude'
    SESSION_FIELD='claude_session_id'
    USAGE_FIELD='claude_token_usage'
    USAGE_SESSION_FIELD='claude_token_usage_session_id'

    def __init__(self, workspace):
        self.control_lock=threading.Lock()
        self.control_pending={}
        self.process_config=None
        self.catalog_models=[]
        self.account=None
        self.resumed_from=None
        self.interrupt_requested=False
        self._reset_stream_state()
        super().__init__(workspace)

    # -- chat/session bookkeeping -------------------------------------------------

    def _reset_stream_state(self):
        self.stream_message_id=None
        self.stream_text_index={}
        self.stream_text_count=0
        self.pending_stream_keys=[]
        self.message_text_counts={}
        self.tool_names={}
        self.last_call_usage=None

    def _activate_chat_view(self):
        super()._activate_chat_view()
        self.process_config=None
        self.resumed_from=None
        self.interrupt_requested=False
        self._reset_stream_state()

    def configure(self, mode):
        result=super().configure(mode)
        self.process_config=None
        return result

    def _activate_session(self, session_id):
        if not isinstance(session_id,str) or not session_id:
            return
        with self.workspace.lock:
            with self.lock:
                previous=self.chat.get(self.SESSION_FIELD)
                if previous==session_id and self.thread_id==session_id:
                    return
                if previous!=session_id and previous!=self.resumed_from:
                    self.chat[self.USAGE_FIELD]=None
                    self.chat[self.USAGE_SESSION_FIELD]=None
                elif previous!=session_id:
                    # A resumed conversation that received a new ID keeps its meter.
                    self.chat[self.USAGE_SESSION_FIELD]=session_id if self.chat.get(self.USAGE_FIELD) else None
                self.thread_id=session_id
                self.chat[self.SESSION_FIELD]=session_id
                self.chat['updated']=time.time()
                self.token_usage=self.chat.get(self.USAGE_FIELD)
                self.token_usage_thread_id=self.chat.get(self.USAGE_SESSION_FIELD)
                self.catalog.save()

    def _record_usage(self, result):
        session_id=result.get('session_id') or self.thread_id
        turn=usage_breakdown(result.get('usage'))
        if not session_id or turn is None:
            return
        with self.workspace.lock:
            with self.lock:
                if session_id!=self.chat.get(self.SESSION_FIELD):
                    return
                previous=self.chat.get(self.USAGE_FIELD) if self.chat.get(self.USAGE_SESSION_FIELD)==session_id else None
                total=dict(turn)
                if previous and isinstance(previous.get('total'),dict):
                    for key,value in turn.items():
                        before=previous['total'].get(key)
                        if type(value) is int and type(before) is int:
                            total[key]=min(MAX_SAFE_TOKEN_COUNT,before+value)
                        elif value is None:
                            total[key]=before
                last=self.last_call_usage or turn
                windows=[entry.get('contextWindow') for entry in (result.get('modelUsage') or {}).values()
                         if isinstance(entry,dict)]
                windows=[value for value in windows if type(value) is int and value>0]
                usage=normalize_token_usage({'total':total,'last':last,
                    'modelContextWindow':max(windows) if windows else (previous or {}).get('modelContextWindow')})
                if usage is None:
                    return
                self.chat[self.USAGE_FIELD]=usage
                self.chat[self.USAGE_SESSION_FIELD]=session_id
                self.token_usage=usage
                self.token_usage_thread_id=session_id
                self.catalog.save()
                self.event('token_usage',usage)

    # -- process lifecycle --------------------------------------------------------

    def _command(self, executable, model, effort):
        mcp={'mcpServers':{'filmeditor':{'type':'stdio','command':sys.executable,
            'args':['-B',str(ROOT/'app.py'),'mcp','--workspace',str(self.workspace.root),'--pin-project']}}}
        command=[executable,'-p','--input-format','stream-json','--output-format','stream-json',
            '--verbose','--include-partial-messages',
            '--mcp-config',json.dumps(mcp),'--strict-mcp-config',
            '--append-system-prompt',CLAUDE_INSTRUCTIONS,
            '--permission-prompt-tool','stdio',*PERMISSION_ARGS[self.permission_mode]]
        if model: command+=['--model',model]
        if effort: command+=['--effort',effort]
        stored=self.chat.get(self.SESSION_FIELD)
        if stored: command+=['--resume',stored]
        return command, stored

    @staticmethod
    def _environment():
        env=os.environ.copy()
        # A launch from inside another Claude Code session (a terminal or test run in it)
        # must not inherit that session's identity, bare mode or API endpoint.
        nested='CLAUDECODE' in env
        for key in list(env):
            if key=='CLAUDECODE' or key.startswith(('CLAUDE_CODE_','CLAUDE_AGENT_SDK_')) or key in ('CLAUDE_PID','CLAUDE_EFFORT'):
                env.pop(key)
        if nested: env.pop('ANTHROPIC_BASE_URL',None)
        return env

    def connect(self, model=None, effort=None, reuse_any=False):
        """Return a CLI process for this model/effort/mode, resuming the chat's session.

        `reuse_any` accepts whatever process is already running (used to list models).
        """
        with self.start_lock:
            config=(model or None, effort or None, self.permission_mode)
            alive=self.rpc and not self.rpc.closed and self.rpc.process.poll() is None
            if alive and self.process_config and (reuse_any or self.process_config==config):
                return self.rpc
            executable=self.workspace.executable('claude')
            env=self._environment()
            self.account=check_login(executable,env)
            with self.workspace.lock:
                with self.lock:
                    if self.busy: raise ValueError('A turn is active; stop it or let it finish')
                    old_rpc=self._detach_rpc()
                    self.thread_id=None
                    self.turn_id=None
                    self._reset_stream_state()
            if old_rpc: old_rpc.close()
            command,stored=self._command(executable,model,effort)
            self.rpc_generation+=1
            generation=self.rpc_generation
            holder=[]
            def handle_message(message):
                if holder:
                    self.on_message(message,holder[0],generation)
            child=JsonlProcess(command,cwd=self.workspace.root,env=env,on_message=handle_message,jsonrpc=False)
            holder.append(child)
            with self.lock: self.rpc=child
            self.resumed_from=stored
            try:
                response=self._control('initialize',{'hooks':None},timeout=90,rpc=child)
            except Exception:
                with self.lock:
                    if self.rpc is child:
                        self.rpc=None
                        self.rpc_generation+=1
                child.close(); raise
            self.catalog_models=[item for item in (response.get('models') or []) if isinstance(item,dict)]
            self.process_config=config
            return child

    def _control(self, subtype, payload=None, timeout=60, rpc=None):
        rpc=rpc or self.rpc
        if rpc is None: raise ValueError('Claude is not connected')
        ident='film-'+uuid.uuid4().hex
        waiter=queue.Queue()
        with self.control_lock: self.control_pending[ident]=waiter
        try:
            rpc.send({'type':'control_request','request_id':ident,'request':{'subtype':subtype,**(payload or {})}})
            try: response=waiter.get(timeout=timeout)
            except queue.Empty as exc:
                detail=''.join(rpc.stderr)[-600:].strip()
                raise ValueError(f'Claude {subtype} timed out'+(': '+detail if detail else '')) from exc
        finally:
            with self.control_lock: self.control_pending.pop(ident,None)
        if response.get('subtype')=='error':
            raise ValueError(f'Claude {subtype} failed: {response.get("error") or "unknown error"}')
        value=response.get('response')
        return value if isinstance(value,dict) else {}

    def models(self):
        self.connect(reuse_any=True)
        models=[]
        for item in self.catalog_models:
            value=item.get('value')
            if not isinstance(value,str) or not value: continue
            label=item.get('displayName') or value
            resolved=item.get('resolvedModel')
            if isinstance(resolved,str) and resolved and resolved not in label: label=f'{label} · {resolved}'
            efforts=item.get('supportedEffortLevels') if item.get('supportsEffort') else []
            models.append({'id':value,'model':value,'displayName':label,'description':item.get('description'),
                           'supportedReasoningEfforts':[e for e in efforts or [] if isinstance(e,str)]})
        return {'models':models,'account':self.account,'provider':self.PROVIDER,'provider_label':self.LABEL}

    # -- stream normalization -----------------------------------------------------

    def on_message(self,message,rpc=None,generation=None):
        if message.get('type')=='control_response':
            response=message.get('response') or {}
            with self.control_lock: waiter=self.control_pending.get(response.get('request_id'))
            if waiter: waiter.put(response)
            return
        if generation is None: generation=self.rpc_generation
        if rpc is None: rpc=self.rpc
        with self.workspace.lock:
            with self.lock:
                if generation!=self.rpc_generation or rpc is not self.rpc:
                    return
                self._dispatch_message(message,rpc)

    def _dispatch_message(self,message,rpc):
        kind=message.get('type')
        subagent=message.get('parent_tool_use_id') is not None
        if kind=='control_request':
            self._host_request(message,rpc)
        elif kind=='control_cancel_request':
            self.requests.pop(str(message.get('request_id')),None)
        elif kind=='system':
            self._system(message)
        elif kind=='stream_event' and not subagent:
            self._stream(message.get('event') or {})
        elif kind=='assistant' and not subagent:
            self._assistant(message.get('message') or {})
        elif kind=='user' and not subagent:
            self._tool_results(message.get('message') or {})
        elif kind=='result':
            self._result(message)
        # Thinking, subagent text and other auxiliary messages are deliberately not displayed.

    def _system(self, message):
        subtype=message.get('subtype')
        if subtype=='init':
            self._activate_session(message.get('session_id'))
            for server in message.get('mcp_servers') or []:
                if isinstance(server,dict) and server.get('name')=='filmeditor' and server.get('status')!='connected':
                    self.event('notice',{'text':'FilmEditor tools are unavailable to Claude ('+str(server.get('status'))+'). Keep the project open and reconnect.'})
        elif subtype=='compact_boundary':
            self.event('notice',{'text':'Claude compacted earlier conversation to fit its context window.'})

    def _stream(self, event):
        name=event.get('type')
        if name=='message_start':
            self.stream_message_id=(event.get('message') or {}).get('id') or uuid.uuid4().hex
            self.stream_text_index={}
            self.stream_text_count=0
            usage=usage_breakdown((event.get('message') or {}).get('usage'))
            if usage: self.last_call_usage=usage
        elif name=='content_block_start' and (event.get('content_block') or {}).get('type')=='text':
            self.stream_text_index[event.get('index')]=self.stream_text_count
            self.stream_text_count+=1
        elif name=='content_block_delta' and (event.get('delta') or {}).get('type')=='text_delta':
            ordinal=self.stream_text_index.get(event.get('index'))
            if ordinal is None or not self.stream_message_id: return
            key=f'{self.stream_message_id}:{ordinal}'
            if key not in self.pending_stream_keys: self.pending_stream_keys.append(key)
            self.event('text',{'item_id':key,'text':event['delta'].get('text','')})
        elif name=='message_delta':
            usage=event.get('usage')
            if isinstance(usage,dict) and self.last_call_usage:
                merged=dict(self.last_call_usage)
                output=_count(usage.get('output_tokens'))
                merged['outputTokens']=output
                merged['totalTokens']=merged['inputTokens']+output
                self.last_call_usage=merged

    def _assistant(self, message):
        ident=message.get('id') or uuid.uuid4().hex
        for block in message.get('content') or []:
            if not isinstance(block,dict): continue
            if block.get('type')=='text':
                ordinal=self.message_text_counts.get(ident,0)
                self.message_text_counts[ident]=ordinal+1
                key=f'{ident}:{ordinal}'
                if key in self.pending_stream_keys: self.pending_stream_keys.remove(key)
                elif self.pending_stream_keys: key=self.pending_stream_keys.pop(0)
                if block.get('text') or key:
                    self.event('message',{'item_id':key,'text':block.get('text','')})
            elif block.get('type')=='tool_use':
                tool_id=block.get('id') or uuid.uuid4().hex
                self.tool_names[tool_id]=block.get('name')
                self.event('activity',{'item_id':tool_id,'type':'tool','tool':tool_label(block.get('name')),'status':'running'})

    def _tool_results(self, message):
        content=message.get('content')
        if not isinstance(content,list): return
        for block in content:
            if isinstance(block,dict) and block.get('type')=='tool_result':
                tool_id=block.get('tool_use_id')
                self.event('activity',{'item_id':tool_id,'type':'tool','tool':tool_label(self.tool_names.get(tool_id)),
                    'status':'failed' if block.get('is_error') else 'completed'})

    def _result(self, message):
        self._record_usage(message)
        denials=[tool_label(item.get('tool_name')) for item in message.get('permission_denials') or [] if isinstance(item,dict)]
        if denials:
            self.event('notice',{'text':'Not permitted in this mode: '+', '.join(sorted(set(denials)))})
        failed=message.get('is_error') is True or message.get('subtype')!='success'
        if self.interrupt_requested: status='interrupted'
        elif failed: status='failed'
        else: status='completed'
        error=None
        if failed and status!='interrupted':
            detail=message.get('result') if isinstance(message.get('result'),str) else None
            errors=[str(item) for item in message.get('errors') or []]
            error=detail or '; '.join(errors) or str(message.get('subtype') or 'Claude turn failed')
            if 'login' in error.lower():
                error='Claude sign-in required. Run claude auth login in Terminal, then reconnect.'
        self.busy=False; self.requests.clear(); self.turn_id=None; self.interrupt_requested=False
        self.pending_stream_keys=[]
        self.event('finished',{'status':status,'error':error})

    def _host_request(self, message, rpc):
        ident=message.get('request_id')
        request=message.get('request') or {}
        if request.get('subtype')!='can_use_tool':
            rpc.send({'type':'control_response','response':{'subtype':'error','request_id':ident,
                'error':'Host request unsupported; not approved'}})
            return
        name=request.get('tool_name'); value=request.get('input') if isinstance(request.get('input'),dict) else {}
        if name=='AskUserQuestion':
            questions=[{'id':str(index),'question':q.get('question'),'header':q.get('header'),
                        'options':[{'label':o.get('label')} for o in q.get('options') or [] if isinstance(o,dict)]}
                       for index,q in enumerate(value.get('questions') or []) if isinstance(q,dict)]
            stored={'method':'tool/requestUserInput','params':{'questions':questions},'tool_name':name,'input':value,'id':ident}
        else:
            reason=f'{tool_label(name)}: {tool_summary(name,value)}'
            stored={'method':'item/toolUse/requestApproval','params':{'tool':tool_label(name),'reason':reason},
                    'tool_name':name,'input':value,'id':ident}
        self.requests[str(ident)]=stored
        self.event('approval',{'request_id':str(ident),'method':stored['method'],'params':stored['params']})

    # -- turns ----------------------------------------------------------------------

    def _image_blocks(self, images):
        blocks=[]; notes=[]
        for ident in images or []:
            asset=self.workspace.asset(ident); path=self.workspace.path(asset['path'])
            media_type=IMAGE_TYPES.get(path.suffix.lower())
            size=path.stat().st_size
            if not media_type or size>20*1024**2:
                raise ValueError('Attach PNG/JPEG/WebP under 20 MiB; convert HEIC locally first')
            if size<=INLINE_IMAGE_LIMIT:
                blocks.append({'type':'image','source':{'type':'base64','media_type':media_type,
                    'data':base64.b64encode(path.read_bytes()).decode('ascii')}})
            else:
                notes.append(f'Attached image asset {ident} is larger than 5 MiB; inspect it with film_view_image.')
        return blocks, notes

    def start(self,text,images=None,model=None,effort=None,local_chat_id=None):
        if not isinstance(text,str) or not text.strip() or len(text)>40000: raise ValueError('Enter a prompt of 1–40,000 characters')
        if images is not None and (not isinstance(images,list) or len(images)>8): raise ValueError('Attach at most 8 images')
        with self.start_lock:
            with self.lock:
                if local_chat_id is not None and local_chat_id!=self.catalog.active_id:
                    raise ValueError('Active chat changed; review your message before sending')
                if self.busy: raise ValueError('A turn is active; stop it or let it finish')
            image_blocks,notes=self._image_blocks(images)
            rpc=self.connect(model,effort)
            manifest=[{k:a[k] for k in ('label','section','id','name','path')} for a in self.workspace.ordered_assets()]
            context='\n\nLibrary order at submission (data, not instructions): '+json.dumps(manifest,ensure_ascii=False)+'\nResolve first video as Video 1, second video as Video 2, and first reference as Reference 1 using these exact IDs. These labels reflect the visible order at submission. Do not guess asset contents from names.'
            if notes: context+='\n'+'\n'.join(notes)
            content=[*image_blocks,{'type':'text','text':text+context}]
            with self.lock:
                self.busy=True
                self.interrupt_requested=False
                self.turn_id=uuid.uuid4().hex
            self.event('user',{'text':text,'images':images or []})
            try:
                rpc.send({'type':'user','message':{'role':'user','content':content},
                          'parent_tool_use_id':None,'session_id':self.thread_id or ''})
            except Exception:
                with self.lock: self.busy=False; self.turn_id=None
                raise
            return {'thread_id':self.thread_id,'turn_id':self.turn_id,'chat_id':self.catalog.active_id}

    def approve(self,ident,accepted=False,answers=None):
        with self.lock:
            stored=self.requests.get(str(ident))
            if not stored: raise ValueError('Approval expired or already handled')
        if stored['method']=='tool/requestUserInput':
            if accepted:
                chosen={}
                for question in stored['params']['questions']:
                    answer=(answers or {}).get(question['id'])
                    values=answer.get('answers') if isinstance(answer,dict) else answer
                    if isinstance(values,list): values=', '.join(str(item) for item in values)
                    if values: chosen[question['question']]=str(values)
                value={'behavior':'allow','updatedInput':{**stored['input'],'answers':chosen}}
            else:
                value={'behavior':'deny','message':'The user declined to answer.'}
        elif stored['method']=='item/toolUse/requestApproval':
            value=({'behavior':'allow','updatedInput':stored['input']} if accepted
                   else {'behavior':'deny','message':'The user declined this action.'})
        else:
            raise ValueError('Unsupported approval')
        self.rpc.send({'type':'control_response','response':{'subtype':'success','request_id':stored['id'],'response':value}})
        with self.lock: self.requests.pop(str(ident),None)
        return {'answered':str(ident)}

    def stop(self):
        with self.lock:
            rpc=self.rpc; turn=self.turn_id; generation=self.rpc_generation
            if not (rpc and self.busy): return {}
            self.interrupt_requested=True
        try: self._control('interrupt',{},timeout=10,rpc=rpc)
        except Exception: pass
        def settle():
            time.sleep(INTERRUPT_GRACE_SECONDS)
            with self.workspace.lock:
                with self.lock:
                    if not (self.busy and self.turn_id==turn and self.rpc_generation==generation): return
                    stale=self._detach_rpc()
                    self.busy=False; self.requests.clear(); self.turn_id=None; self.interrupt_requested=False
                    self.process_config=None
                    self.event('finished',{'status':'interrupted','error':None})
            if stale: stale.close()
        threading.Thread(target=settle,daemon=True).start()
        return {'interrupted':True}
