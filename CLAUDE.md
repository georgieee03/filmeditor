@AGENTS.md

# Claude Code notes for FilmEditor

`AGENTS.md` above is shared with Codex and stays the source of truth. Where it names a
Codex-only mechanism, Claude Code sessions use these equivalents.

## Embedded chat provider

The in-app chat runs the installed Claude Code CLI (`film/claude.py`) in stream-json print
mode with the pinned `filmeditor` MCP server. Codex (`film/codex.py`) remains selectable with
`FILM_AI_PROVIDER=codex`. Both share `film/assistant.py` (named chats, event log, permission
mode) and the same MCP tools, revision checks and undo history. See
`docs/AI_PROVIDER_HANDOFF.md`.

## Maintenance team roles

The GPT-6 models named in `AGENTS.md` are not available in Claude Code. The owner asked on
2026-10-16 to convert this workspace for Claude; these project subagents in `.claude/agents/`
fill the same roles. Pass the agent name explicitly; each file pins its model and effort.

| AGENTS.md role | Claude Code equivalent |
| --- | --- |
| Lead (Sol) | The main Claude session: decides, integrates, verifies, updates the handoff |
| Astra reviewer (`xhigh`) | `astra-reviewer` subagent, read-only, Opus at `xhigh` |
| Luna support (`max`) | `luna-support` subagent, Opus at `max`, disjoint file ownership |
| Cleanup Crew chat | `cleanup-crew` subagent; Claude cannot message the Codex Cleanup Crew chat |

If the owner wants different models or efforts, edit those files rather than substituting
silently. Keep the task cycle in `maintenance/WORKFLOW.md`: plan → reviewer → bounded support
tasks → checks → reviewer → exact cleanup plan → handoff update.

## Checks

```sh
source .local/mac-env.sh
"$FILM_PYTHON" -B -m unittest discover -s tests -v
for f in web/*.js; do node --check "$f"; done
```

Live chat turns need a signed-in Claude Code CLI (`claude auth status`); FilmEditor never
reads or stores Anthropic credentials. Fixture runs (`tests/fixture_claude.py`) do not
establish live Claude or native-app acceptance.
