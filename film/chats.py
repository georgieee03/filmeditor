"""Durable per-project catalog for embedded AI conversations (Claude or Codex)."""
from __future__ import annotations

import json
import time
import uuid

from .core import atomic


CATALOG_VERSION = 1
MAX_HISTORY = 800


def provider_fields(claude_session_id=None, claude_usage=None, claude_usage_session_id=None):
    """Claude keeps its own session and usage; Codex keeps thread_id/token_usage."""
    return {
        'claude_session_id': claude_session_id,
        'claude_token_usage': claude_usage,
        'claude_token_usage_session_id': claude_usage_session_id,
    }


class ChatCatalog:
    """Stores named chats while retaining the legacy single-chat files as mirrors."""

    def __init__(self, workspace):
        self.workspace = workspace
        self.path = workspace.root / '.film/chats.json'
        self.legacy_history_path = workspace.root / '.film/chat.json'
        with workspace.lock:
            if self.path.exists():
                self.data = self._read_catalog()
            else:
                self.data = self._migrate_legacy()
                self.save(mirror_history=False)
            self._validate_active()

    def _read_catalog(self):
        try:
            value = json.loads(self.path.read_text())
        except (OSError, ValueError) as exc:
            raise ValueError('Chat catalog is unreadable; preserve it before recovery') from exc
        if not isinstance(value, dict) or value.get('version') != CATALOG_VERSION or not isinstance(value.get('chats'), list):
            raise ValueError('Chat catalog has an unsupported format')
        chats = []
        seen = set()
        for source in value['chats']:
            if not isinstance(source, dict):
                continue
            ident = source.get('id')
            if not isinstance(ident, str) or not ident or ident in seen:
                continue
            seen.add(ident)
            history = source.get('history', [])
            if not isinstance(history, list):
                history = []
            thread_id = source.get('thread_id')
            if not isinstance(thread_id, str) or not thread_id:
                thread_id = None
            usage = source.get('token_usage')
            usage_thread_id = source.get('token_usage_thread_id')
            if not isinstance(usage, dict) or usage_thread_id != thread_id:
                usage = None
                usage_thread_id = None
            claude_session_id = source.get('claude_session_id')
            if not isinstance(claude_session_id, str) or not claude_session_id:
                claude_session_id = None
            claude_usage = source.get('claude_token_usage')
            claude_usage_session_id = source.get('claude_token_usage_session_id')
            if not isinstance(claude_usage, dict) or claude_usage_session_id != claude_session_id:
                claude_usage = None
                claude_usage_session_id = None
            name = source.get('name')
            if not isinstance(name, str) or not name.strip():
                name = f'Chat {len(chats) + 1}'
            chats.append({
                'id': ident,
                'name': name.strip()[:80],
                'created': source.get('created') if isinstance(source.get('created'), (int, float)) else time.time(),
                'updated': source.get('updated') if isinstance(source.get('updated'), (int, float)) else time.time(),
                'archived': source.get('archived') is True,
                'thread_id': thread_id,
                'history': [entry for entry in history[-MAX_HISTORY:] if isinstance(entry, dict)],
                'token_usage': usage,
                'token_usage_thread_id': usage_thread_id,
                **provider_fields(claude_session_id, claude_usage, claude_usage_session_id),
            })
        if not chats:
            raise ValueError('Chat catalog contains no recoverable chats')
        return {
            'version': CATALOG_VERSION,
            'active_chat_id': value.get('active_chat_id'),
            'chats': chats,
        }

    def _migrate_legacy(self):
        try:
            history = json.loads(self.legacy_history_path.read_text())
        except (OSError, ValueError):
            history = []
        if not isinstance(history, list):
            history = []
        history = [entry for entry in history[-MAX_HISTORY:] if isinstance(entry, dict)]
        thread_id = self.workspace.data.get('thread_id')
        saved_thread = self.workspace.data.get('codex_token_usage_thread_id')
        usage = self.workspace.data.get('codex_token_usage')
        if not isinstance(thread_id, str) or not thread_id:
            thread_id = None
        if not isinstance(usage, dict) or saved_thread != thread_id:
            usage = None
            saved_thread = None
        now = time.time()
        ident = uuid.uuid4().hex
        return {
            'version': CATALOG_VERSION,
            'active_chat_id': ident,
            'chats': [{
                'id': ident,
                'name': 'Chat 1',
                'created': now,
                'updated': now,
                'archived': False,
                'thread_id': thread_id,
                'history': history,
                'token_usage': usage,
                'token_usage_thread_id': saved_thread,
                **provider_fields(),
            }],
        }

    def _validate_active(self):
        active = self.get(self.data.get('active_chat_id'))
        if active and not active['archived']:
            return
        available = next((chat for chat in self.data['chats'] if not chat['archived']), None)
        if available is None:
            available = self.data['chats'][0]
            available['archived'] = False
        self.data['active_chat_id'] = available['id']
        self.save(mirror_history=False)

    @property
    def active_id(self):
        return self.data['active_chat_id']

    @property
    def active(self):
        return self.get(self.active_id)

    def get(self, ident):
        return next((chat for chat in self.data['chats'] if chat['id'] == ident), None)

    def listing(self):
        return [{
            'id': chat['id'],
            'name': chat['name'],
            'archived': chat['archived'],
            'active': chat['id'] == self.active_id,
            'thread_id': chat['thread_id'],
            'claude_session_id': chat.get('claude_session_id'),
            'message_count': sum(entry.get('kind') in ('user', 'message') for entry in chat['history']),
        } for chat in self.data['chats']]

    def save(self, *, mirror_history=True):
        atomic(self.path, json.dumps(self.data, ensure_ascii=False, indent=2).encode())
        if mirror_history:
            active = self.active
            history = active['history'] if active else []
            atomic(self.legacy_history_path, json.dumps(history, ensure_ascii=False).encode())

    def create(self, name):
        ident = uuid.uuid4().hex
        now = time.time()
        chat = {
            'id': ident,
            'name': name,
            'created': now,
            'updated': now,
            'archived': False,
            'thread_id': None,
            'history': [],
            'token_usage': None,
            'token_usage_thread_id': None,
            **provider_fields(),
        }
        self.data['chats'].append(chat)
        self.data['active_chat_id'] = ident
        return chat

    def rename(self, ident, name):
        chat = self.get(ident)
        if not chat:
            raise ValueError('Chat not found')
        chat['name'] = name
        chat['updated'] = time.time()
        return chat

    def archive(self, ident, replacement_id=None):
        chat = self.get(ident)
        if not chat:
            raise ValueError('Chat not found')
        if chat['archived']:
            raise ValueError('Chat is already archived')
        if ident == self.active_id:
            replacement = self.get(replacement_id)
            if not replacement or replacement['archived'] or replacement['id'] == ident:
                raise ValueError('Keep at least one available chat in this project')
            self.data['active_chat_id'] = replacement['id']
        chat['archived'] = True
        chat['updated'] = time.time()
        return chat

