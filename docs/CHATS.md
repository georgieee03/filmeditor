# Project chats

Each FilmEditor project has a private named-chat catalog at `.film/chats.json`.
The catalog stores each chat's stable local ID, name, archived status, durable
conversation history and the active chat ID, plus separate provider fields: the
Claude session ID and usage (`claude_session_id`, `claude_token_usage`) and the
Codex thread ID and usage (`thread_id`, `token_usage`). Claude is the default
provider; a chat's first Claude turn starts a new Claude session even when the
chat already has a Codex thread, and each provider resumes only its own ID.
The native app and local HTTP interface use the same `/api/codex/chats`
routes.

The first open of an older project migrates its existing `.film/chat.json`
history and the matching `project.json` thread and token-usage fields into one
named `Chat 1`. Migration writes the catalog atomically and leaves the original
legacy history file intact. The legacy `project.json` thread and usage fields,
and `.film/chat.json`, continue to mirror the active chat for compatibility.

Creating a chat switches to it and leaves the previous chat intact. Switching
reloads that chat's history and usage; the project timeline remains shared, so
every chat must inspect its current revision before editing. Rename changes only
the local display name. Archive marks a chat unavailable for selection while
retaining its local history and saved session or thread ID; FilmEditor never
asks either provider to delete a remote conversation. At least one chat remains active.

Chat create, switch and archive operations serialize with turn start and fail
while a turn is starting or running. A project runs one AI conversation at a
time. Switching retires the current agent process (Claude Code CLI or Codex app-server) and rejects callbacks
from its generation, including notifications without a thread ID. Model and
permission settings remain project-wide. The compatibility `/api/codex/reset`
route creates and activates a new named chat; it no longer erases prior chat
history.

The HTTP API is authenticated in the same way as the other local project APIs:

| Method | Route | Request |
| --- | --- | --- |
| GET | `/api/codex/chats` | — |
| POST | `/api/codex/chats/create` | `{"name":"Edit plan"}`; name may be omitted |
| POST | `/api/codex/chats/switch` | `{"id":"<local-chat-id>"}` |
| POST | `/api/codex/chats/rename` | `{"id":"<local-chat-id>","name":"Edit plan"}` |
| POST | `/api/codex/chats/archive` | `{"id":"<local-chat-id>"}` |
| POST | `/api/codex/start` | Existing turn fields plus optional `{"local_chat_id":"<local-chat-id>"}` to reject a send if the active chat changed while it was being submitted. |

Names are displayed as text. Archived chats remain in the catalog and manager
list for reference, but cannot be selected in the current UI.
