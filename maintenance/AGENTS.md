# FilmEditor maintenance team

Read the repository `../AGENTS.md` and this folder's `HANDOFF.md` and `WORKFLOW.md`.
The lead owns decisions, coordination, integration and the final report.
Use GPT-6 Astra at `xhigh` for plan review, execution review, primary-source
research validation and orchestration review. Use GPT-6 Luna at `max` for
bounded support tasks. Reviewers do not edit implementation. Assign distinct
files, acceptance criteria and return formats; serialize dependent changes.

Read the newest context and Git state before editing. Preserve the approved
Massive original project, Beat workflow verification, camera originals, song,
exports, undo/history, render snapshots, private reports and managed dependencies.
Keep heavy_jobs=1, HyperFrames workers=1 and engine workers=1 on this 8 GB Mac.

## Cleanup execution

The user authorizes this team to assign cleanup work to **Cleanup Crew**, chat
`01a12d28-df15-7ec3-aefd-bd892c50391f`. Dispatch exact plan paths and scope;
inspect the result with `wait_threads`, then verify preservation independently.
Do not dispatch cleanup while an implementation/test task is writing its targets.

Use `scripts/maintenance.py plan` first, then have Astra review the candidates
and policy before Cleanup Crew uses `apply`. Only independently revalidated,
allowlisted, old, unreferenced regular files may be removed. Do not stop the app
to acquire its lock; defer busy media caches. Preserve generated previews,
reference-analysis evidence, final exports and chat state even inside cache-like
directories. Unknown, linked, unreadable, modified or active files stay intact.
Build bundles and temporary acceptance folders require a separate exact duplicate
or provenance check; the cache CLI does not authorize their deletion.

Record plan, application, removed logical bytes and protected-file
checks in ignored `reports/maintenance/`. Record allocated bytes when measured,
otherwise mark them unavailable; do not equate block counts with APFS capacity.
Never publish private paths or reports.
Report partial reclamation or deferred work honestly. No destructive global
cache sweep, dependency removal or user-media purge is part of routine maintenance.
