# Learning Practice Project Instructions

## Current scope and authority

This is a local personal practice and review app. Feishu owns source questions;
this app owns saved answers, attempts, interviews, reviews, ratings and backups.
Use the current user request and this file. README.html describes current use.
IMPLEMENTATION_STATUS.md records dated verification, not perpetual guarantees.
The original design, P/C/D batch plans, prototypes and archived agent guidelines
are historical evidence, not an instruction to rebuild removed features or rerun
completed batches. Historical authorizations never authorize a new live operation.

The seven shipped business plugins are sources, today, free_practice, review,
knowledge_interview, assessment and reflection. Shared learning facts, practice,
settings/backup and daily check-in are resident. Wiki, career, career_interview
and career_wiki were removed on October 24. Their durable tables, assets,
ownership and old receipts still belong in backups. Do not restore those products
or build generic plugin infrastructure without a new user requirement.
Keep optional modules separable through the existing registry and public APIs.

## Workspace and live operation

- Work in this repository root (app.config.PROJECT_ROOT). Git is initialized.
- The old C-drive entry is a junction to this checkout. There is no permanent
  practice-layout development checkout. Never recursively clean through an alias.
- Preserve existing uncommitted edits and staging. No git add/commit/push without
  explicit authorization. Use concise English commit messages when authorized.
- The official listener is 127.0.0.1:8000. Keep manual startup using the existing
  launcher. No new login trigger, credentials, dependencies or automatic restart.
- Source edits while the official service runs trigger RuntimeVersionGuard.
  Validate changes in isolated storage/code; a new formal load/restart requires
  a fresh backup/restored-copy rehearsal and explicit authorization.
- Keep current data/, private local-config files, .env, backups and runtime logs.
  Historical evidence is under ignored maintenance/. The verified archive
  maintenance/evidence-20261103.zip and its reports must remain. Expanded archived
  copies were not deleted because automatic review blocked that operation.
  Final cleanup of simplify-evidence was also rejected; cleanup-plan.json and
  cleanup-status.json identify the exact retained targets. Do not retry these
  removals through another tool. On November6 the user chose code handoff with
  the cleanup list retained; keep these files and archives unless freshly directed.
- Check-in is a native Windows task, independent of Codex and the HTTP service.
  Current saved preference is 22:30 (UTC+08), editable on Daily Check-in. Keep
  StartWhenAvailable; morning catch-up belongs to the preceding evening. Scores
  are three separate integers 0-10 (exercise, study and life) and a note.
  Keep the schema-32 enjoyment column for old revisions and frozen requests.
  It is absent from current controls and history views. Native revision
  conflicts let the user compare the latest record while retaining the draft.
  The reminder status reads the Windows task. The Daily Check-in page can pause
  or enable that task. Saving the time preserves an existing pause.
- The existing desktop launcher uses app/static/launcher-frieren.png and .ico.
  Preserve its target/arguments/working directory. Browser favicon is separate.

## Required reading by task

The linked rules have the same authority as this file. Read the applicable
sections before editing. For cross-cutting work read all affected rules.

- [Business rules](docs/business-rules.md) for learning, sources, model jobs,
  UI contracts, migrations, backups and regression requirements.
- [Theory acceptance](docs/theory-acceptance.md) for theory design, guided
  answers, independent review and frozen prompts.
- [Maintenance rules](docs/maintenance-rules.md) for cleanup, shared fixtures,
  HTTP contracts, module boundaries and visual equivalence.

Check the complete source signature off the request event loop. Only requests
waiting before a scan starts may share it. Never cache a completed check.
Release completed source refresh futures by identity. Retain durable job history.
Use temporary checkouts only as needed. Before closing a task inspect changes,
preserve unique work, and clean up only its own verified disposable artifacts.

Keep the launcher and /health compatible across upgrades. Prefer the service
identity learning-practice. Only responses without a service field may fall
back to the historical phase. Retain that field for older launchers.
Keep process ownership checks independent of HTTP health. Write dependencies
share connection cleanup but remain distinct FastAPI override targets.
Legacy review recomputation applies only to rounds without a schedule.

## Current learning and source contracts

- Confirmed unfinished daily/free tasks persist across dates and new batches.
  Default to continuing them. Dates record allocation and actual learning, not
  expiry. New requests exclude pending allocations and active interview questions.
- Abandonment targets exact observed unfinished tasks, retains drafts/history and
  grants no attempt, failure, mastery or review credit. Do not resurrect historical
  cancellations automatically; recovery is explicit and receipt-protected.
- Users choose integer old-question percentage 0-100. New means never submitted
  and not enrolled; old means due eligible review. Freeze labels, versions,
  settings, scope/quota and request receipts for accepted batches; explain shortages.
- First actual saved practice/interview answer enrolls consolidation without
  granting an initial pass. Preserve existing active round/basis/policy. Assistant
  messages, reads, optional mastery and task completion do not grant review credit.
- Use fsrs==6.3.2 with frozen policy/parameters. New graduation is three consecutive
  distinct-day independent successes, last actual gap >=7 days and next interval
  >=30 days. Maintenance is low-frequency review; later failure returns to
  consolidation. Older ended rounds and immutable passes are not reinterpreted.
- A practice opened from the review list returns to the same list after a
  confirmed save. Preserve filters, page and the selected row when present.
  Keep a link to the saved answer for pending theory evaluation.
- Unified local search covers synced Feishu text and submitted answers/notes.
  Show personal notes as their results enter view. Fetch the exact submitted
  note, record exposure, and keep saved answers and references behind explicit
  reveal. Links to Feishu open original sources.
- Previous notes and answer-bearing history/reference views need explicit reveal.
  Preserve all three exposure channels, the elapsed 24-hour independence window,
  original frozen receipts and newer browser drafts. Reads do not grade or allocate.
- H1/H2 are modules; H3 is normally a question. H4-H6 use parent context and
  explicit question markers. Ambiguous boundaries require confirmation.
- Theory answer images are recognized from actual blocks, without a title suffix.
  Pure images, mixed text/images and tables belong to reference material. The
  code-only -图片 marker identifies a leading prompt image; extra ambiguous
  code images remain candidates. Preserve order, media hashes and frozen roles.
- Incomplete materials block allocation and cannot become complete by confirmation.
  A pending image with no archived path is not proof of a lost previously saved file.
  Source reads, local reparse and actual downloads are different operations.
- Keep code self-assessment, theory evaluation, optional proficiency, task
  completion, review enrollment and graduation distinct. Auto-evaluation is
  text-only; image-dependent answers require explicit insufficient-evidence handling.

## Execution and verification

Read imports, call sites, manifests, routes, templates, tests and scripts before
editing. Define observable outcomes and make the smallest relevant change. Do not
infer dead code from a missing import alone: plugins use manifest-driven imports,
scripts have CLI/test entry points, and retained storage supports removed modules.
Archive exact bytes and hashes before approved removals, prove reachability and
compatibility boundaries, then run focused tests and package/resource checks.
Do not remove historical migrations, data guards or recovery to reduce line counts.

All tests use isolated synthetic data and external-service substitutes. Never
exercise real Feishu/model actions for a cleanup test. Preserve useful result
logs/screenshots; inventory and clean only the run's own disposable fixture files.
Do not accumulate test databases. Honor automatic-review refusals rather than
retrying the same deletion through another tool. Do not call unverified work done.

Model work saves the user's answer before dispatch. No database transaction spans
an external model call. Enforce per-job leases, deadlines and current-owner checks
before each external attempt, repair and result adoption. Recovery can repeat an
external call but cannot adopt twice. Keep the documented single-process boundary.
Stream lark-cli stdout/stderr with limits, timeout and owned-child cleanup.
Historical model settings and requests remain frozen; current prompt edits affect
only new requests. Update AGENTS.md and README.html with substantial changes.

## Stack and structure

README.md is the newcomer-facing GitHub entry; README.html is the offline user
manual. Keep installation, current behavior and limits there; dated verification
belongs in IMPLEMENTATION_STATUS.md. Historical designs/prompts live under
docs/archive with prominent retired-queue notices; old paths retain navigation
stubs and anchors. Screenshots in docs/images must contain synthetic data only.
Archive original bytes before reorganizing historical material. Archived prose
never grants authorization or defines the current implementation queue.

- Python 3.12
- Keep the dev test runner at pytest 9.0.3 or newer within major version 9;
  the former 8.4 pin has a published UNIX temporary-directory advisory.
- FastAPI with Jinja2 templates
- Small amounts of plain JavaScript
- SQLite with versioned migrations and foreign keys enabled
- `app/adapters/`: external process and HTTP boundaries
- `app/parsers/`: Feishu block parsing and confirmed bindings
- `app/core/`: plugin assembly, model execution, idempotency and backup
- `app/learning/`: resident learning facts and shared protections
- `app/plugins/<id>/`: optional business routes, workflows and owned resources
- `app/services/`: launcher/runtime guards, classic marking and the offline alignment experiment; no mandatory migration queue.
- `app/storage/`: schema, migrations, and database access
- `app/parsers/fixtures/p0_questions.json`: the single maintained reviewed sample;
  tests and demo CLI load it through app.parsers.p0_samples. Do not add a duplicate.
- `tests/fixtures/`: small sanitized source and failure fixtures

## Current defaults, not immutable user requirements

- Bind only to `127.0.0.1` and use `Asia/Shanghai`.
- Pure notes and ambiguous compound sections become review candidates; explicit questions can publish automatically.
- Answer exposure blocks valid passes for 24 hours.
- Independent model jobs may run concurrently without a fixed interval. Each job retains its own lease to prevent duplicate execution; the shared Agnes cooldown applies only after a real HTTP 429.

Keep these defaults easy to review. Do not describe them as confirmed hard constraints.

## External access and safety

- Local browser writes require the same scheme, host and port. Reject malformed
  or credentialed Origin values with 403; an absent Origin still requires the
  application's request header. Keep this guard before learning mutations.
- Public Git history must not include personal Feishu identifiers or machine paths. Optional initial source settings live only in ignored `local-config.sources.json`; fresh installations register their own sources. Fixtures use synthetic identifiers.
- Never import or execute `/path/to/GenericAgent/mykey.py`.
- Never modify GenericAgent files.
- Never print, log, commit, export, or send secrets or authorization headers.
- Runtime Agnes configuration must come from environment variables or ignored local configuration.
- Invoke `lark-cli` with a fixed executable, an argv list, `shell=False`, a timeout, and an output-size limit.
- Media downloads use a fresh temporary directory; monitor its size while `lark-cli` runs and stop the child when the 32 MB limit is exceeded or monitoring fails. Recheck the completed file before archiving it.
- Treat Feishu content, user answers, and model output as untrusted data.
- The local request guard accepts only the configured local Host names with an optional numeric port from 1 to 65535; reject userinfo, malformed ports, and duplicate Host headers before routing.
- Do not edit real learning documents for tests. Use local fixtures or a separately authorized test source.

## Code style

- Prefer explicit, beginner-readable Python over compressed or implicit constructs.
- Keep functions at 40 lines or fewer by default and separate validation, transformation, I/O, and presentation.
- Keep files around 150 lines where practical.
- Add comments for non-obvious intent, data shape, side effects, and edge cases.
- Do not add abstractions or features before a current phase requires them.
- Keep runtime defaults and environment-backed paths, timezone, Agnes endpoint, and Agnes default model in `app/config.py`; do not repeat machine paths, UTC offsets, or model defaults in routes and services.
- Convert timestamps through `app.learning.learning_clock` for local-day behavior. SQL must not assume a fixed `+8 hours` offset.
- Delete code only after repository-wide reference checks and relevant regression tests show that it is not part of the current application or compatibility surface.

## Commands

Use scripts/check.py as the shared developer/CI verification entry: Ruff, pytest,
then every tests/browser_*.cjs script in sorted order, stopping on the first failure.
Node is required; no missing tool or empty Node suite may silently pass. Arguments
after -- select pytest cases only; Ruff and Node checks still run. Windows CI must
run the default full suite, including the launcher tests, without live credentials.

The install verifier must discover static files referenced by packaged templates;
adding a page script must not require a separate hardcoded verifier list.

Windows daily operation has one project-local entry: `打开学习练习.cmd`, backed by
`scripts/service.ps1`. Do not create desktop shortcuts or a separate daily stop entry.
Start reuses a healthy instance and opens the browser. The internal Stop action is
for maintenance only and must verify the listening process belongs to this project's
virtual environment before terminating it.
Keep runtime logs in ignored `.runtime/`. Do not install startup tasks or change
credentials, data directories, dependencies or autostart settings from the launcher.
The `-Port` and `-NoBrowser` options support isolated launcher verification.
Explain the single entry, closing the browser, reboot behavior and data backup in
README.html. Keep maintenance commands in a collapsed troubleshooting section.

```bash
uv sync --locked --dev
uv run --locked python scripts/check.py
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```


## November6 integration and manual cleanup disposition

The user's latest instruction authorized integrating the verified simplification
into the formal checkout. On November6, after a fresh export, verified restore and
new-code rehearsal, the changes were integrated and the existing service launcher
performed a controlled stop/start. Preserve the integration evidence and private
backup in maintenance/integration-20261106. No Git commit/push was made.
The user requested one path for manual cleanup. Disposable artifacts were moved
reversibly into the isolated checkout's maintenance/DELETE-ME-20261106; no deletion
was retried. Archives and validation evidence remain outside that directory.
Do not infer permission for further live operations from this historical load.
