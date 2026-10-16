"""Provider-neutral state for embedded FilmEditor AI conversations.

The provider subclasses (`film.codex.Codex`, `film.claude.Claude`) own their
process, authentication and event normalization. This base owns the named-chat
lifecycle, the bounded event log polled by the UI and the shared permission mode.
Each provider keeps its remote conversation ID and token usage in its own chat
fields, so a Codex thread is never resumed as a Claude session or vice versa.
"""
from __future__ import annotations
from collections import deque
import os
import threading
import uuid
from .chats import ChatCatalog

PERMISSION_MODES = ('full-access', 'auto-review', 'ask')


class AssistantSession:
    PROVIDER = 'assistant'
    LABEL = 'Assistant'
    # Chat-catalog fields that hold this provider's remote conversation and usage.
    SESSION_FIELD = 'thread_id'
    USAGE_FIELD = 'token_usage'
    USAGE_SESSION_FIELD = 'token_usage_thread_id'

    def __init__(self, workspace):
        self.workspace=workspace
        self.rpc=None
        self.lock=threading.RLock()
        self.start_lock=threading.RLock()
        self.catalog=ChatCatalog(workspace)
        self.rpc_generation=0
        self.chat=self.catalog.active
        self.history_path=workspace.root/'.film/chat.json'
        history=self.chat['history']
        self.events=deque(history[-800:],maxlen=800)
        self.sequence=max((e['id'] for e in self.events),default=0)
        self.epoch=uuid.uuid4().hex
        self.requests={}
        self.thread_id=None
        self.turn_id=None
        self.busy=False
        self.token_usage=self.chat.get(self.USAGE_FIELD)
        self.token_usage_thread_id=self.chat.get(self.USAGE_SESSION_FIELD)
        with self.workspace.lock:
            self._sync_workspace_chat()

    def _sync_workspace_chat(self):
        """Select the active chat; providers may mirror it into project fields."""
        self.chat=self.catalog.active

    def _activate_chat_view(self):
        """Reset the event cursor and load the selected chat's durable history."""
        history=self.chat['history']
        self.events=deque(history[-800:],maxlen=800)
        self.sequence=max((event.get('id',0) for event in self.events if type(event.get('id')) is int),default=0)
        self.epoch=uuid.uuid4().hex
        self.requests.clear()
        self.thread_id=None
        self.turn_id=None
        self.busy=False
        self.token_usage=self.chat.get(self.USAGE_FIELD)
        self.token_usage_thread_id=self.chat.get(self.USAGE_SESSION_FIELD)

    def _detach_rpc(self):
        """Invalidate callbacks now; the returned child is closed after state locks release."""
        rpc=self.rpc
        self.rpc=None
        self.rpc_generation+=1
        return rpc

    def _idle_for_chat_change(self):
        if self.busy:
            raise ValueError(f'Wait for the current {self.LABEL} turn to finish before changing chats')

    @staticmethod
    def _chat_name(name, fallback):
        if name is None:
            return fallback
        if not isinstance(name,str) or not name.strip() or len(name.strip())>80:
            raise ValueError('Enter a chat name of 1–80 characters')
        return name.strip()

    def chat_state(self):
        with self.lock:
            return {'active_chat_id':self.catalog.active_id,'chats':self.catalog.listing(),'epoch':self.epoch,
                    'provider':self.PROVIDER,'provider_label':self.LABEL}

    def create_chat(self, name=None):
        with self.start_lock:
            self._idle_for_chat_change()
            name=self._chat_name(name,f'Chat {len(self.catalog.data["chats"])+1}')
            with self.workspace.lock:
                with self.lock:
                    self._idle_for_chat_change()
                    old_rpc=self._detach_rpc()
                    self.catalog.create(name)
                    self.catalog.save()
                    self._sync_workspace_chat()
                    self._activate_chat_view()
            if old_rpc: old_rpc.close()
            return {'created':True,**self.chat_state()}

    def switch_chat(self, ident):
        with self.start_lock:
            self._idle_for_chat_change()
            target=self.catalog.get(ident)
            if not target or target['archived']:
                raise ValueError('Chat not found or archived')
            if ident==self.catalog.active_id:
                return self.chat_state()
            with self.workspace.lock:
                with self.lock:
                    self._idle_for_chat_change()
                    old_rpc=self._detach_rpc()
                    self.catalog.data['active_chat_id']=ident
                    self.catalog.save()
                    self._sync_workspace_chat()
                    self._activate_chat_view()
            if old_rpc: old_rpc.close()
            return self.chat_state()

    def rename_chat(self, ident, name):
        name=self._chat_name(name,None)
        with self.start_lock:
            self._idle_for_chat_change()
            with self.workspace.lock:
                with self.lock:
                    self._idle_for_chat_change()
                    self.catalog.rename(ident,name)
                    self.catalog.save()
            return self.chat_state()

    def archive_chat(self, ident):
        with self.start_lock:
            self._idle_for_chat_change()
            chat=self.catalog.get(ident)
            if not chat:
                raise ValueError('Chat not found')
            replacement_id=None
            if ident==self.catalog.active_id:
                replacement=next((item for item in self.catalog.data['chats']
                                  if not item['archived'] and item['id']!=ident),None)
                if replacement is None:
                    raise ValueError('Keep at least one available chat in this project')
                replacement_id=replacement['id'] if replacement else None
            was_active=ident==self.catalog.active_id
            with self.workspace.lock:
                with self.lock:
                    self._idle_for_chat_change()
                    old_rpc=None
                    if was_active:
                        old_rpc=self._detach_rpc()
                    self.catalog.archive(ident,replacement_id)
                    self.catalog.save()
                    if was_active:
                        self._sync_workspace_chat()
                        self._activate_chat_view()
            if old_rpc: old_rpc.close()
            return {'archived':True,**self.chat_state()}

    def event(self,kind,data):
        with self.workspace.lock:
            with self.lock:
                self.sequence+=1
                value={'id':self.sequence,'kind':kind,'data':data}
                self.events.append(value)
                if kind in ('user','message','finished','error'):
                    self.chat['history']=[event for event in self.events if event['kind']!='text'][-800:]
                    self.catalog.save()

    @property
    def permission_mode(self):
        # Stored under the original key so projects keep their saved choice.
        return self.workspace.data.get('codex_permissions','full-access')

    def configure(self, mode):
        if mode not in PERMISSION_MODES: raise ValueError('Unknown permission mode')
        with self.start_lock:
            if self.busy: raise ValueError('Stop the current turn before changing permissions')
            with self.workspace.lock:
                with self.lock:
                    if self.busy: raise ValueError('Stop the current turn before changing permissions')
                    self.workspace.data['codex_permissions']=mode; self.workspace.save()
                    old_rpc=self._detach_rpc()
                    self.thread_id=None
            if old_rpc: old_rpc.close()
        return {'mode':mode}

    def _current_token_usage(self):
        return self.token_usage if self.token_usage_thread_id==self.chat.get(self.SESSION_FIELD) else None

    def _disconnected_message(self):
        return f'{self.LABEL} disconnected; reconnect before another turn'

    def snapshot(self,after=0):
        with self.workspace.lock:
            with self.lock:
                if self.busy and self.rpc and (self.rpc.closed or self.rpc.process.poll() is not None):
                    self.busy=False; self.requests.clear()
                    self.event('error',{'message':self._disconnected_message()})
                return {'busy':self.busy,'epoch':self.epoch,'chat_id':self.catalog.active_id,
                    'active_chat_id':self.catalog.active_id,'chats':self.catalog.listing(),
                    'provider':self.PROVIDER,'provider_label':self.LABEL,
                    'permission_mode':self.permission_mode,'events':[e for e in self.events if e['id']>after],
                    'approvals':[{'request_id':k,'method':v['method'],'params':v.get('params',{})} for k,v in self.requests.items()],
                    'token_usage':self._current_token_usage()}

    def reset(self):
        result=self.create_chat()
        result['reset']=True
        return result

    def close(self):
        with self.start_lock:
            with self.workspace.lock:
                with self.lock:
                    rpc=self._detach_rpc()
            if rpc: rpc.close()


def provider_class():
    """Return the embedded chat provider; Claude unless FILM_AI_PROVIDER=codex."""
    name=os.environ.get('FILM_AI_PROVIDER','claude').strip().lower()
    if name=='codex':
        from .codex import Codex
        return Codex
    if name!='claude':
        raise ValueError('FILM_AI_PROVIDER must be claude or codex')
    from .claude import Claude
    return Claude


def create_assistant(workspace):
    return provider_class()(workspace)
