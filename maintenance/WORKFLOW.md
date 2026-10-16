# FilmEditor maintenance workflow

## Instruction scope and roles

`/Users/georgejobi/filmeditor/AGENTS.md` is the entrypoint for workspace chats;
`source/AGENTS.md` governs repository work. Read this maintenance folder
explicitly when working outside it. Codex discovers guidance toward its current
directory and applies nearer instructions later; keep instruction files concise
and put operational details here. Existing chats must read updated files now;
new sessions discover the applicable chain at startup.

| Role | Model / effort | Responsibility |
| --- | --- | --- |
| Lead | GPT-6.1 Sol / max, or current user-selected lead | Decide scope, integrate, verify, reconcile docs |
| Independent reviewer | GPT-6 Astra / xhigh | Plan, execution, research and orchestration review |
| Support | GPT-6 Luna / max | Bounded investigations and implementation, distinct file ownership |
| Cleanup Crew | Existing dedicated chat | Apply the exact reviewed cleanup plan and return evidence |

The lead keeps the final decision. A reviewer finding triggers correction and
appropriate revalidation; it does not manufacture a user approval gate. Use
explicit model/effort overrides and a compact handoff for every delegated task.
If the requested model is unavailable, report it and obtain direction before
substitution. One lead, one reviewer and at most two support agents fit this
session's four slots. Heavy media work remains serial regardless of agent count.

## Task cycle

1. Read HANDOFF.md, relevant prior-chat status and current Git state. Define the
   specific bug or outcome, preservation boundary and evidence needed.
2. Gather read-only facts. Send Astra the proposed plan, primary-source links,
   file ownership, concurrency decisions and acceptance criteria.
3. Resolve Astra's material findings. Give Luna disjoint bounded tasks. Keep
   shared-file integration and dependent actions with the lead.
4. Inspect returned diffs. Run meaningful targeted tests and required source
   checks. Use isolated native acceptance for native behavior; fixture checks
   alone cannot qualify installed runtime behavior.
5. Have Astra review final diffs, evidence and orchestration. Fix findings and
   rerun only the checks justified by those changes.
6. After writers finish, produce a cleanup plan and send it to Cleanup Crew
   within the standing user authorization. Wait for its completed result,
   independently verify preservation and record deferred work.
7. Update HANDOFF.md and the appropriate behavior/validation docs. Report actual
   changed files, test results, current runtime state and material limits.

## Chat coordination

Codex's **FilmEditor maintenance** sidebar section was created for the maintenance
lead, Cleanup Crew and Rebuild Premiere-style editor chats. Verify membership
after moving them. The owner renamed the saved project **filmeditor**, with canonical `source/`
primary folder. Existing chats retain their recorded cwd until separately migrated;
verify that state before retiring the Kden compatibility link. Keep task assignments in one owner chat; assign file and
resource ownership before concurrent work. Use a shared handoff, rather than
relying on one chat's recollection. This section is organization, not a scheduler.

Embedded editor conversations share a project and its timeline. Select the
intended chat before starting work. Switching conversations must preserve their
history and token usage and must wait for the current turn to finish. Every chat
must inspect a fresh timeline revision before editing; a prior chat's revision
is never authority to overwrite a newer manual or agent edit.

## Cache maintenance

Use the Python 3.10+ runtime configured in `.local/mac-env.sh`:

```sh
source .local/mac-env.sh
"$FILM_PYTHON" -B scripts/maintenance.py audit
"$FILM_PYTHON" -B scripts/maintenance.py plan
"$FILM_PYTHON" -B scripts/maintenance.py --help
```

`plan` records an exact candidate inventory. After reviewer validation, Cleanup
Crew applies the saved plan using the syntax shown by the CLI's `apply --help`.
The policy keeps previews, analysis evidence, originals, generated assets, final
videos, project and chat state, undo backups, reports and dependency installations.
Media deletion needs the native library's exclusive lock. If the app is open,
defer that part without stopping it; source bytecode can still be reclaimed.
An expired/changed plan or unreadable reference store requires a fresh plan.
Plan/apply evidence stays local in ignored reports. Audit after a maintenance
task and when storage pressure is reported. Future timed runs require a requested
schedule; no background deletion daemon is installed by this workflow.

## Measurement and acceptance

Report storage in decimal GB and/or binary GiB with units, separating logical
file bytes, allocated blocks, source/dependencies, installed apps, projects,
originals, exports, caches and archived content. APFS clones/hardlinks/snapshots
can make summed allocated blocks differ from unique physical usage; volume free
space is the separate source of truth for capacity.

Record process ancestry and sample interval for CPU/RSS. Attribute descendants
only when ownership is established. RSS sums may double-count shared pages;
whole-system swap and unrelated browsers/Codex cannot be charged to FilmEditor.
GPU, energy and cloud model compute are unknown unless measured explicitly.
Separate idle API latency, warm metadata reads, source decode, proxy generation,
preview rendering and final export speed. Record cold/warm state, settings and
content duration for throughput claims. An idle snapshot cannot establish long
timeline, 4K/HDR or realtime effect performance.

## Official sources

Checked 2026-10-11:

- [OpenAI AGENTS.md guidance](https://learn.chatgpt.com/docs/agent-configuration/agents-md): instruction discovery, precedence and scope.
- [OpenAI subagent guidance](https://learn.chatgpt.com/docs/agent-configuration/subagents): bounded delegation, model/effort selection, coordination and custom agents.
- [OpenAI model catalog](https://developers.openai.com/api/docs/models): named GPT-6 model roles and supported reasoning settings.

The task cycle, retention policy, chat assignments and cache TTL are project
decisions based on the owner's request and local evidence. They are not OpenAI
requirements. AGENTS.md guides behavior; it does not itself start agents or jobs.
