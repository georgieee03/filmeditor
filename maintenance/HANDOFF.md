# FilmEditor maintenance continuation

## Mission and authority

Maintain and fix FilmEditor in `/Users/georgejobi/filmeditor/source`. The owner
requested this lead, Astra at Extra High for plan/execution/research/orchestration
review, Luna support agents, chat management, compute/storage/speed analysis and
a conservative cache-clearing system run through Cleanup Crew.

## Context sources

- **Rebuild Premiere-style editor** — `codex://threads/01a11e5b-5d74-72f2-b274-2f6cf1638600`.
  Read its latest four turns and repository `docs/CONTEXT_HANDOFF.md` before this
  setup; older details remain in that handoff and `docs/VALIDATION.md`.
- **Cleanup Crew** — `codex://threads/01a12d28-df15-7ec3-aefd-bd892c50391f`.
  Prior cleanup removed verified duplicate app builds, a previous app backup,
  Python caches and small obsolete temporary artifacts. Records are local under
  `reports/cleanup-20261011*.json`; do not repeat their already-completed work.
- **Add FilmEditor maintenance workflow** — `codex://threads/01a12d5a-0d11-7e61-9fa6-b0e88133255a`.
  Maintenance owner chat. The FilmEditor maintenance section was created;
  tools accepted chat moves, but sidebar membership readback must be verified.

## Established state

Setup baseline: clean repository `main`, HEAD
`f0ad48657b45b50102487fe55fff5f6f42478974`. Installed native FilmEditor uses
AppKit/WKWebView, stdio backend and private Unix MCP. MLT/FFmpeg handle picture
editing/rendering; HyperFrames handles authored motion scenes. Codex inference
uses the existing ChatGPT-authenticated service.

Latest prior qualification reports 256 source tests and native validation of
beat planning, reference analysis, audio extraction, token metering, desktop ↔
embedded chat editing and videos-only delivery folders. These are prior recorded
results, not tests rerun by this setup. Read the newest validation record for
exact evidence. No Premiere parity, realtime GPU effects, broad HDR/Log or
long-film qualification is established.

Preserve **Massive — Codex original edit**, its entire project, exact final movie,
song and source media. Preserve **Beat workflow verification** and the current
feature/music acceptance reports. Private retention records identify exact paths;
do not infer dispensability from names or from a project's use for testing.
Keep heavy_jobs=1 and HyperFrames/engine workers=1 on this 8 GB M1.

## Review decisions

Astra approved the maintenance plan with explicit gates: native-library lock
held through media-cache revalidation and removal, exact leaf-file allowlists,
fail-closed reference scanning, stale/tampered-plan and symlink protection.
Preview movies and reference-analysis outputs remain protected. Embedded chat
management must serialize with turn start and ignore callbacks from retired
RPC generations; legacy conversation history must survive migration.

## Resume procedure

Read current Git state, this file, and the latest local report before making a
new claim about runtime or storage. For a new maintenance task, follow WORKFLOW.md:
plan → Astra review → bounded Luna tasks → integration/checks → Astra execution
review → exact Cleanup Crew assignment → verified handoff.

Setup implementation/measurement results will be appended below when verified.

## Workspace organization — 2026-10-11

Cleanup Crew moved the same physical workspace to `/Users/georgejobi/filmeditor`
and the repository to `source/`. The old `/Users/georgejobi/Kden` points to the
new root, and root `filmeditor` points to `source`, preserving existing chats,
MCP configuration and virtual-environment shebangs without duplicate data.
`.local/mac-env.sh` now uses canonical source paths. Git HEAD, branch, index and
working changes survived. Historical evidence remains unchanged.

The original MP3 moved unchanged, with inode and SHA-256 preserved, to
`/Users/georgejobi/Movies/FilmEditor/audio/Drake - Massive.mp3`; a source-tree
symlink retains its old path. Both protected project copies remain intact.
The media library, installed app and all existing evidence were preserved.

The reviewed seven-day cache plan selected zero files and reclaimed zero bytes.
Cleanup Crew removed the verified duplicate build app: 184,268,778 logical bytes
/ 199,684,096 summed allocated bytes. These counts are not an observed APFS
capacity change. Private records are in `reports/maintenance-20261011/`.

Latest owner instruction: use the canonical filmeditor workspace for all future
work and delete Kden **only after nothing still requires it**. Use explicit
canonical workdirs in tools now. Venv/MCP path references are being relocated;
existing Codex chats still record old cwd and must be retargeted through supported
controls before the Kden alias can be safely removed.

The owner updated the project. Live `list_projects` verified **filmeditor**,
primary folder `/Users/georgejobi/filmeditor/source`, and Git recognition.
Existing chat cwd migration remains separate. The latest live readback reports
Add FilmEditor maintenance workflow and Cleanup Crew at the canonical workspace
root. Rebuild Premiere-style editor, Extract and save to folder, and the
historical Set up and assess Kdenlive chat still record Kden. This is a recent-chat
listing, not a complete archived-history census. Built-in project moves did not
rewrite those older saved paths. The sidebar section also retains pending client
identities for the lead/Crew despite accepted moves; their actual project
membership reads null and needs reconciliation through supported controls.
The supported experimental settings API has no accessible existing-daemon
transport in this app session; do not launch a competing server or inject into
stdio. Preserve the Kden link until canonical cwd readback is verified for every
affected active and archived chat. No raw preference/session database edits.

## Verified maintenance build

The configured suite passed **288 tests, no skips** from the canonical checkout.
Installed native chat-management acceptance passed **20 checks**, reopen,
signature and unchanged shared timeline; fixture history, no model calls.
All 33 bundled app/Python/web files matched source. Astra independently verified
86 protected media/timeline files (195,151,560 bytes), zero mismatches, and the
unobstructed native screenshot. Normal FilmEditor reopened at the project library.
Detailed private overview: `reports/maintenance-20261011/OVERVIEW.md`.

Exact duplicate build removal was separately authorized by the maintenance lead
after installed-build verification, amending the read-only organization proposal;
it was not part of the zero-file cache plan. The previous app remains a rollback
backup while the owner tries the updated editor.

## Runtime references verified

Cleanup Crew relocated four venv shebangs and three activation scripts plus the
FilmEditor MCP command/args and canonical trust entries. Python, pip, Playwright
and shell activation checks passed; unrelated config values and permissions are
unchanged. Historical pyvenv creation metadata stays intact. Astra independently
checked all eight changed files and parsed configuration. Private record:
`reports/maintenance-20261011/runtime-relocation-result.json`.

## Sedona live observation — 2026-10-11

The owner requested read-only monitoring of an embedded-chat reel edit. Private
observations and the project-pinned native API helper are under ignored
`reports/maintenance/sedona-monitor/`. A five-minute heartbeat named
`monitor-sedona-reel-edit` watches only the current requested run and pauses on
completion or scope change. It must remain quiet on unchanged state and avoid
creative edits, extra model turns, renders, project switching or restarts.

At 18:11 MST the chat was actively inspecting scenes; no edit or render for this
request had completed. A stabilization attempt was rejected because source pixel
aspect metadata is unknown. The saved sequence remained horizontal. Prior
preview completions predate this requested edit and do not qualify the new reel.
Use fresh native busy/events and revision-consistent snapshots; the independent
desktop thread reader labeled the turn interrupted while the native editor was
working, so its status is insufficient for live diagnosis. Resume from the
private latest observation and notification record to avoid duplicate alerts.

## Claude conversion — 2026-10-16

The owner asked (in a Claude Code session) to convert the workspace for Claude and
make Claude the embedded chat instead of Codex. The GPT-6 Astra/Luna team was not used:
those models are unavailable in Claude Code, and this session did the work directly.

- `CLAUDE.md` at the workspace root and in `source/` import the shared `AGENTS.md` and map
  the Codex-only roles to project subagents in `source/.claude/agents/`
  (`astra-reviewer` Opus/xhigh read-only, `luna-support` Opus/max, `cleanup-crew`).
  Claude cannot message the Codex Cleanup Crew chat.
- Embedded chat: `film/claude.py` drives the installed Claude Code CLI over stream-json
  with the pinned FilmEditor MCP server. Chat lifecycle moved verbatim into
  `film/assistant.py`; `film/codex.py` keeps only its adapter and remains selectable with
  `FILM_AI_PROVIDER=codex`. Chats store Claude sessions in separate fields from Codex
  threads. UI routes and internal identifiers keep their `codex` names; visible text says Claude.
- Source suite: **303 tests passed** (`unittest discover`), all `web/*.js` pass
  `node --check`. Claude coverage is fixture-only (`tests/fixture_claude.py`).
- The owner signed in the bundled Claude Code CLI (`claude auth login`). Shells started from
  a Claude desktop session inherit `CLAUDE_CODE_SIMPLE` and related variables that hide the
  sign-in; `film/claude.py` now strips them from its child process.
- Rebuilt and installed `~/Applications/FilmEditor.app` (signature valid, bundle matches
  source). The install rotates the old app to `FilmEditor.previous.app`, so the earlier
  rollback copy was first preserved as `FilmEditor.previous-20261011.app`.
- Live native read-only Claude turn passed on a disposable synthetic project. It used
  film_status, film_assets and inspect_project (one failed call, then a successful retry),
  had no approvals or edits, and the backend stopped cleanly. Evidence:
  `reports/claude-live-20261016/`.
- Not done: a live Claude edit/render or AI edit workflow, commit/push, and regenerating
  `SOURCE_MANIFEST.json` for the new files before `scripts/publish.py`.
