# Incremental simplification

The user authorized the reviewed cleanup plan on November 5, 2026. Work proceeds
in small verified batches in an isolated Git worktree. This is source maintenance,
not authorization to restart the formal service, call external services or publish.
Application behavior, durable records, frozen requests and recovery remain the
acceptance boundary. All eleven code/documentation items are now verified; the
separate final disposable-file cleanup was rejected by automatic approval. On
November6 the user chose code handoff with the cleanup list retained, so deletion
is no longer required for this handoff. No rejected deletion was retried. Current
result/limitations below supersede old batch continuation and blocking notes. Do not change assertions or remove tests to pass a batch.

| Item | Scope | State |
| --- | --- | --- |
| 1 | Move shared test builders out of test modules | Verified: all 126 cross-test imports eliminated |
| 2 | One verification entry and Windows CI, including Node checks | Local full entry verified; workflow ready, hosted run not executed |
| 3 | Readable template and CSS formatting with visual verification | Review template and shared CSS verified at desktop/narrow widths |
| 4 | Shared route dependency aliases, preserving required/optional headers | Verified shared aliases, identical HTTP/dependency contracts |
| 5 | Current README entry and clearly archived historical instructions | Verified: handbook, archive provenance, old anchors and local links |
| 6 | Single maintained sample fixture after archival/reference checks | Verified: unused duplicate archived/removed; tests, demo and wheel resources pass |
| 7 | Separate resident API responsibilities without changing contracts | Verified: 40 unchanged symbols, identical OpenAPI/dependencies, 111 regressions |
| 8 | Extract practice page context without changing queries | Verified: context/HTML/190 SQL statements match; 149 focused tests |
| 9 | Consolidate common free-practice steps while retaining both contracts | Verified: 7 pre-refactor contracts, 92 differential scenarios, 151 regressions |
| 10 | Move task cancellation events out of HTTP utilities | Verified: exact listener move, cancellation/queue checks and 63 Python cases |
| 11 | Separate static model definitions, preserving exact prompt bytes | Verified: 11 definitions/37 freezes match; 101 focused and 1085 full cases |

Keep legacy hash formats, migrations, historical ownership and backup support.
No new framework, ORM, generic plugin system or dependency is part of this plan.
License selection remains the user's decision.

## Batch 1: practice test builders

Move seed_question and make_plan unchanged from tests/test_practice_review.py
into tests/learning_fixtures.py and update their import sites. Preserve all test
functions and assertions. Verify helper AST equality, test collection identity,
Python regressions, Ruff and unchanged app/scripts repository content.

Verified on November 5, 2026 in the isolated worktree:

- Before edits: all 1061 Python cases passed in 422.36 seconds, including the
  eight real Windows launcher cases against synthetic services and temporary ports.
- After edits: 1053 Python cases passed in 167.96 seconds. The eight launcher cases
  were not repeated: their tests, application and scripts were unchanged, and their
  baseline had just passed. This is not a second 1061-case execution.
- Both checkouts collect the same ordered list of 1061 test IDs.
- Both moved helper ASTs are identical. All 728 top-level test function ASTs remain
  identical after normalizing only the migrated import module name.
- Ruff passed. All 232 tracked app/scripts files retain their repository content;
  hash comparison allows Git checkout CRLF conversion, and their Git diff is empty.
- Updated 33 import statements across 32 consumer files; no imports remain from
  tests.test_practice_review. Cross-test imports fell from 126 to 93.

Original test bytes are archived and read-back verified in ignored
maintenance/simplify-evidence/before-test-builders.zip. Python output, collected IDs,
hash manifest and structural-check.json are retained in that evidence directory.
No formal service, learning data, external service, dependency or Git commit was
changed. The entire cleanup plan remains open; continue item 1 one helper family
at a time before moving to item 2.

Fixture cleanup is pending: automatic approval rejected the PowerShell command
that would inventory and remove this batch's baseline-fixtures and after-fixtures,
returning only `blocked by policy`. The entire command did not execute. These
synthetic test directories remain; do not retry their deletion through another
tool or report cleanup as complete. Logs and the original-test archive are kept.

## Batches 2-4: source and pool builders

Move pure heading/text block builders into tests/source_fixtures.py first and
verify parser behavior. Then migrate the frozen draft/block builders used by sync
tests, verify sync behavior, and finally move pool into tests/learning_fixtures.py.
Each move preserves the implementation. Fixture modules must have no dependency
on test modules.

Verified on November 5, 2026:

- Batch 2 moved heading/text_block; parser and heading/direction tests: 34 passed.
- Batch 3 moved draft/blocks; sync/audit/repair tests: 34 passed.
- Batch 4 moved pool after its dependencies; workflow/free-batch/carryover tests:
  51 passed.
- Aggregate regression excluding the eight unchanged launcher tests: 1053 passed
  in 167.09 seconds. Launcher baseline remains the batch 1 1061-case run.
- Ruff and git diff --check passed. All five moved helper ASTs and all 728
  top-level test function ASTs are identical after normalizing migrated import
  module names. All 1061 collected test IDs match the original baseline.
- All 232 app/scripts repository content hashes still match (allowing checkout
  CRLF conversion). Fixture modules do not import test modules.
- Cross-test imports are now 43, down from 93 after batch 1 and 126 originally.

Evidence is in maintenance/simplify-evidence/: before-source-pool-builders.zip
and its hash manifest, parser-pytest.log, sync-builder-pytest.log, pool-pytest.log,
source-pool-regression.log and source-pool-structural-check.json. The original
archive was read-back verified before edits. New source_fixtures.py is test-only.

Continue item 1 with the remaining service doubles, table fixtures and scenario
builders, one family at a time. Do not treat the five named example helpers as
completion of all shared test dependencies. Items 2-11 remain pending.

A read-only fixture-size-inventory.json records roughly 2.4 GiB of synthetic
test artifacts at this point. Prior rejected cleanup targets remain untouched;
no alternate deletion method was attempted. Keep test result evidence and avoid
repeating broad tests without a new change or unresolved concern.

## Remaining item 1 batches

Continue from the 43 remaining imports. Group pure source builders, external
service doubles, sync scenarios and practice scenarios by purpose. Keep their
existing payloads, defaults and clocks. In particular submitted_theory uses the
September 1 clock from its original module, not the learning evidence clock.
Migrate dependencies before callers; preserve local imported names where two
different text_block contracts need distinct fixture function names.

The next verification compares original test/helper ASTs and collected IDs, then
runs the affected test families before a cumulative regression.

Verified results on November 5, 2026:

- Source client/Wiki-node group: 59 passed; table group: 42 passed; sync scenario
  group: 99 passed; practice scenario group: 64 passed; model/plugin group: 114 passed.
- The cumulative run of all 42 modules affected by these final moves: 499 passed
  in 68.79 seconds. This does not claim another full-suite or launcher execution.
- All 23 moved functions/classes/constants match original ASTs. Only the second
  text_block function name changed to review_text_block; imports alias it back to
  its original local name. Its body, arguments and defaults are unchanged.
- All 728 top-level test function ASTs match the original baseline after excluding
  imports; assertions and other executable test logic are unchanged. All 1061
  collected test IDs remain identical. The submitted_theory clock matches its
  original September 1 value, independently of the learning evidence clock.
- No static import of a tests.test_* module remains anywhere in tests. All 232
  app/scripts repository content hashes match, allowing checkout newline conversion.
  Ruff and git diff --check pass. The formal checkout remains clean.

Archive and evidence: before-remaining-builders.zip, before-remaining-hashes.json,
remaining-moves.json, remaining-structural-check.json, the five group logs and
remaining-regression.log in maintenance/simplify-evidence/. The archive was
read-back hash checked before edits. The one-off migration script is evidence,
not a shipped application tool.

Item 1 is verified. Continue item 2: a shared fail-fast verification entry, then
Windows/Python 3.12 CI using that entry and the existing Node scripts. The overall
cleanup plan is not complete. Previously rejected fixture deletions remain pending
and have not been retried; retained evidence is not a claim of completed cleanup.

## Item 2: shared verification and Windows CI

Implement scripts/check.py with standard-library subprocess execution and no app
imports. Resolve paths from its source checkout, discover existing Node scripts,
fail explicitly if Node or scripts are missing, and stop on any failed process.
Support pytest arguments after -- while still checking Ruff and Node scripts.
CI installs the locked dev environment and runs this same entry on Windows with
Python 3.12/Node 24, including the real isolated launcher cases. Hosted CI itself
cannot be claimed executed until publication is separately authorized.

Verify failure propagation, missing-tool handling, script discovery and working
directory behavior using synthetic subprocess responses, then execute the real
entry locally. Existing uv is absent from this session PATH, so local verification
uses the project's existing Python executable without installing a tool or dependency.

Verified on November 5, 2026:

- Seven new runner contract cases passed: each stage's failure propagation,
  discovery of a newly added Node script, pytest argument forwarding, root-based
  execution, missing Node, an empty Node suite and an OS process-launch failure.
- Real CLI smoke checks from outside the checkout: help succeeded, missing Node
  exited 2 before running checks, and a synthetic failing Ruff process exited 19
  without starting pytest. Evidence: check-cli-smoke.json.
- The actual entry completed: Ruff passed, all 1068 Python cases passed in
  273.97 seconds (the original 1061 plus seven runner cases), and all 15 existing
  Node scripts passed. Eight real Windows launcher cases were included.
- Actual command: the existing Python executable ran scripts/check.py with only
  pytest cache/temp-path options after --; no cases or stages were skipped.
  Full output: maintenance/simplify-evidence/check-full.log.
- All original 1061 test IDs are preserved. All original 232 app/scripts files
  retain their repository hashes (allowing checkout newline conversion);
  scripts/check.py is an additional file. pyproject.toml and uv.lock are unchanged.
- The workflow YAML parsed and was checked for Windows, Python 3.12/Node 24,
  locked dev installation, the same entry and no launcher exclusion or service
  secrets. The existing local YAML parser was used only for this inspection;
  it is not a new project dependency. Evidence: workflow-check.json and
  check-structural-report.json. Action inputs were checked against official
  actions/checkout@v7, actions/setup-node@v7 and astral-sh/setup-uv@v7 metadata.

README.md, README.html and AGENTS.md document the shared command. CI remains a
reviewable local configuration: no commit, push, remote workflow trigger, uv
installation, dependency change or formal service restart was performed. The
hosted job and fresh uv dependency installation have not run in this session.
Item 2 implementation is complete with that explicit verification limit.
Continue item 3 with one template before broader CSS formatting and visual checks.

## Item 3: review template and shared CSS

Archive original bytes before formatting. Use synthetic isolated review data and
an isolated local HTTP port, never the formal service or learning database. Capture
desktop/narrow baseline screenshots, DOM/layout and CSSOM evidence. Format the
review template first, preserving text-bearing elements and Jinja expressions;
validate it before splitting shared CSS declarations onto separate lines. Retain
selectors, declarations, rule order, media queries and meaningful whitespace.
Acceptance requires browser comparison and focused regressions.

Verified on November 5, 2026, using the Tabbit browser skill:

- review.html expanded from 20 to 126 lines; its longest line fell to 479 characters.
  app.css expanded from 190 to 2005 lines; its longest line is now 86 characters.
  Formatting does not aim to reduce line count. No selectors or declarations were
  merged, reordered or removed. Both files retain the same non-whitespace bytes;
  all Jinja expression/control tokens retain their exact strings and order.
- Captured a before baseline using 59 synthetic questions: code/theory, several
  mastery levels, current and historical rounds, and a second code page. All local
  services used port 18765 and synthetic formatting-data; no formal service/data
  or external system was accessed. Only the isolated preview was restarted.
- After template formatting, then again after CSS formatting, four states matched:
  1440x1000 desktop, 390x844 narrow, expanded explanations/filter/history, and page 2.
  Canonical DOM content/attributes, every measured element rectangle and the whole
  stylesheet CSSOM matched. Comparison ignores whitespace-only text nodes, static
  asset cache-version query strings and a browser-generated empty style attribute;
  meaningful text and style values are preserved. Narrow state has no horizontal
  document overflow and its before/after PNG bytes are identical.
- Desktop/narrow screenshots were visually inspected. Actual filter submission
  produced 18 code and one theory partial-mastery rounds; next-page navigation
  showed seven visible questions; history disclosure opened successfully.
- The first focused run found one legacy test tied to minified CSS spelling:
  146 passed, one failed. Retained that failure log. The test now normalizes only
  whitespace around braces/semicolons before its original assertions. Every assert
  AST in test_web_usability.py is unchanged; no expected guard was weakened.
- Re-ran the shared entry: Ruff passed, all 147 focused Python tests passed in
  14.05 seconds, and all 15 Node scripts passed. This was a focused run, not another
  full Windows launcher execution. Other app/scripts content matches prior hashes.
- Scratch browser page closed, Tabbit finish confirmed without forced cleanup,
  and the isolated preview process was stopped and confirmed absent.

Evidence: before-formatting.zip and formatting-baseline.json, formatting-browser-
baseline.json, formatting-browser-comparison.json, formatting-interactions.json,
formatting-structural-check.json, before/after desktop/narrow PNGs, formatting-tests.log
and formatting-confirmed-tests.log in maintenance/simplify-evidence/. The raw archive
was read-back verified before edits. Preview data and earlier rejected cleanup
targets remain retained; no blocked deletion was retried. Continue item 4.

## Item 4: shared HTTP dependency declarations

Archive the current route/plugin Python sources and capture the complete OpenAPI
schema plus runtime route dependency tree in synthetic storage before edits.
Introduce app/routes/dependencies.py for the three existing database dependencies
and three distinct Idempotency-Key contracts: required, required with length 1-200,
and optional with the signature's original None default. Keep dependency callable
identities and legacy module aliases; do not merge database implementations or
change endpoint bodies. Compare contracts after the move, exercise missing/empty/
oversized keys and dependency overrides, then run focused regressions.

Verified on November 5, 2026:

- Centralized declarations across 21 existing modules into six annotations: three
  database aliases plus required/unbounded, required/1-200-character and optional
  request keys. Replaced all 23 local database alias definitions, nine local
  required-key definitions and matching inline annotations. Existing read/write
  alias names remain available through imports; optional parameters keep None.
- Before/after full OpenAPI (86 paths) and the effective dependency trees for all
  89 routes are identical. Inspection traverses FastAPI's included-router contexts,
  rather than accidentally counting only the directly registered health route.
- All 293 top-level function/class execution bodies are identical after excluding
  annotations. Storage dependency functions are unchanged, including their exact
  callable identities for dependency_overrides. No generic dependency wrapper,
  new validation rule, database implementation or endpoint behavior was introduced.
- Ten new HTTP contract cases verify missing/empty/boundary/oversized request
  keys and independently overriding all three original database dependencies.
  Focused existing answer/recovery/check-in cases plus the new cases: 64 passed.
- Shared verification entry: Ruff, 1070 Python cases in 164.53 seconds and all
  15 Node scripts passed. Only the eight unchanged launcher cases were excluded;
  their last full local run was item 2. All original 1061 IDs remain; total
  collection is 1078 after the seven runner and ten new alias-contract cases.
- Final cosmetic cleanup removed mixed/duplicate carriage returns introduced by
  the one-off writer. The 21 edited modules now use repository LF and small diffs.
  After cleanup, 41 targeted cases and Node checks passed, then the ten alias
  cases passed again after final LF normalization. API/tree/body comparisons
  were repeated against the final bytes. Ruff and git diff --check pass.

Evidence: before-route-aliases.zip and its verified hashes, alias-before-contract.json,
alias-after-contract.json, route-alias-moves.json, route-alias-contract-check.json,
route-alias-final-check.json, alias-regression.log and alias-final.log in
maintenance/simplify-evidence/. Initial import-spacing lint failure was retained
as alias-final-initial-lint.log. Only the intended alias refactor remains in code.
No formal service/data, dependency, commit, push or external system was changed.
Continue item 5; prior refused fixture cleanup remains pending and was not retried.

## Item 5: public entry and documentation history

Restructure README.md for a new reader: purpose, synthetic screenshot, installation,
use, architecture and verification. Rebuild README.html as an offline learning
handbook using the frontend-design skill and the existing green visual language.
Keep meaningful behavior and all legacy section anchors. Use no remote fonts,
scripts or fabricated app screenshots. License choice remains explicitly pending.

Archive old designs, prompts, acceptance records, prototype and the pre-edit root
README bytes before any change. Consolidate histories under docs/archive with
retired-queue notices and fixed relative links. Preserve old paths as navigation
stubs with their headings/explicit anchors so old links remain traceable. Retain
current execution instructions and verification records as current documents.
Check local links/fragments, archive provenance, unchanged app/script hashes and
desktop/narrow layout. No installation, publishing or real-service action is part
of documenting installation commands.


Verified on November 5, 2026:

- README.md now leads with purpose, a synthetic screenshot, installation, use,
  architecture and verification. README.html is an offline green handbook with
  no remote font/script; all eight old HTML IDs and the legacy daily-use link work.
- Ten original documents are archived under docs/archive: eight historical files
  and both pre-edit root READMEs. Original paths retain 328 heading/explicit-anchor
  entries. Each archive carries a retired-queue notice; current instructions link
  directly to the archive. Exact pre-edit bytes and SHA-256 were read-back verified.
- Repaired moved relative links and the old README's already-broken daily-use
  fragment. An absent orphan_race_repro.py historical reference is explicitly
  labelled unavailable, with no invented replacement. All 455 local document links
  across 26 documents resolve, including checked Markdown/HTML fragments.
- All app/scripts hashes match the pre-documentation snapshot. Shared check entry:
  Ruff, 43 focused page tests and all 15 Node scripts passed. No installation or
  fresh environment run is claimed; uv is still absent from this session PATH.
- Tabbit inspected 1440x1000 and actual 390x844 CSS-pixel layouts. Navigation,
  installation/restore disclosure and screenshot loading passed; no outer overflow.
  Initial native viewport checks were rejected when page width did not match.
  Successful evidence uses page-scoped CDP mobile metrics and CDP PNG capture,
  records exact innerWidth, and restores emulation. Screenshots visually inspected.
- Scratch tab closed and finish confirmed with forcedCleanup=false. Preview18766
  stopped; formal checkout remains clean. No application/data/service, credential,
  dependency, commit, push or external action was changed by documentation work.

Evidence: documentation-moves.json, documentation-audit.json, documentation-tests.log,
handbook-checks.json and desktop/narrow handbook PNGs in maintenance/simplify-evidence/.
Continue item 6; the earlier rejected fixture deletion is still not retried.


## Item 6: one maintained reviewed sample

Reference search found only the application SAMPLES_PATH and install verifier;
all sample tests and CLI imports use that application loader. Before removing the
unused test copy, both files were archived and read-back SHA-256 verified equal.
Keep the application JSON and parser implementation unchanged. Verify reviewed
sample tests, demo seeding into fresh synthetic storage, and actual wheel contents
plus the installed-resource verifier from an unpacked wheel on Python 3.12.


Verified on November 5, 2026:

- Both sample copies had SHA-256 abc2eb034d402c49b422d2201be41deaa03d992fce580f482f483795015e7beb.
  Repository search found no reader of tests/fixtures/p0_questions.json. Archived
  both exact files and hash-checked read-back before removing only the unused copy.
- Application sample JSON, loader and CLI code are unchanged. Three sample tests,
  Ruff and all 15 Node scripts passed through the shared check entry. CLI seeding
  into fresh synthetic storage published two code/two theory items and retained
  one ambiguous candidate without publication.
- Built an actual wheel using the existing declared Hatchling build backend in
  pip's temporary isolated build environment, without installing project runtime
  dependencies or changing either environment. The available global builder is
  Python 3.11, so --ignore-requires-python was needed for artifact assembly only.
- Unpacked that wheel and used Python 3.12.10 with -I, explicitly importing the
  unpacked package instead of this checkout. The wheel has exactly one sample JSON,
  byte-identical to the retained source. The actual install verifier passed all
  ten page routes, every template-discovered static asset, schema and sample counts.
  This verifies wheel resources, not a fresh uv dependency installation.
- Evidence: before-sample-dedup.zip, sample-dedup-hashes.json, sample-tests.log,
  sample-seed.json, sample-wheel-build.log and sample-wheel-verify.json. Formal
  checkout/data/service and declared dependencies unchanged; no external service,
  commit or push. Previous rejected fixture deletions remain untouched.

## Item 7: resident API responsibilities

Move endpoint/request-model blocks unchanged from routes/api.py into practice_api,
task_api, knowledge_api and material_api. Keep api.py as router assembly. No paths
or patterns overlap across these groups. Preserve public HTTP contracts and use
explicit aliases only where already required. Update the two test monkeypatch
paths for the moved clock/date names, without changing assertions. Archive prior
source/tests, capture all OpenAPI and dependency contracts, compare executable
ASTs, then run focused safety/material/task tests and a cumulative regression.


Verified on November 5, 2026:

- api.py is now a 15-line router assembly. All 40 endpoint/helper/request-model
  symbols moved with identical ASTs into practice_api, task_api, knowledge_api and
  material_api. Only imports and router assembly changed; no endpoint body changed.
- Full OpenAPI (86 paths) is identical. All 89 route dependency contracts match
  after accounting for the explicitly moved endpoint modules and grouping route
  registration by responsibility; child dependencies retain their callable IDs.
  The groups have no overlapping method/path patterns, so dispatch is unchanged.
- Updated exactly two monkeypatch strings to the new practice clock/task date
  ownership. Test assertion ASTs are unchanged. Focused actual save/restart/time,
  practice/review, cancellation/recovery, material exposure and page tests: 111
  passed in 26.49 seconds; Ruff and all 15 Node scripts passed. Initial import
  spacing lint failure retained, then fixed only new-module import grouping.
- Evidence: before-api-split.zip, api-split-map.json, split-before/after-contract.json,
  api-split-contract-check.json and api-split-focused.log. Original source/tests
  archived and read-back hash checked. No formal service/data/external action.
  Full cumulative tests will run again after the remaining structural changes.

## Item 8: practice page context

Extract one routes/practice_context.py function for the practice-page queries and
context dictionary. Keep all SQL, execution order, frozen task version selection,
row values, conditional queries and template variable names. Return None for a
missing task, leaving HTTP404 and rendering in the route. Archive pages.py before
editing, capture full rendered/template context and SQL traces for synthetic
practice states, compare after extraction, and run the focused page/review suite.
No Repository layer or shared generic abstraction is introduced.


Verified on November 5, 2026:

- practice_page now only obtains context, returns404 for None and renders the
  original practice.html. The new explicit context function retains row objects,
  all original context keys and each original expression's AST. Query statements,
  ordering and conditional reads are unchanged; frozen task versions remain used.
- Before/after actual HTTP renders for eight synthetic task states plus missing404
  have identical full context dictionaries, HTML and ordered traces of all 190 SQL
  statements. States include pending code/theory, can/cannot code, saved theory
  with adopted evaluation, explicit-unable, exposed in-progress and saved code
  interview. No private/live data or external service was used.
- Shared entry: Ruff, 149 focused Python cases in 34.15 seconds and all 15 Node
  scripts passed. Initial lint requesting a dictionary literal was retained; the
  final literal's key/value expression ASTs and actual snapshots were rechecked.
- Evidence: before-practice-context.zip, practice-context-original-hash.json,
  practice-context-before/after.json, practice-context-comparison.json and
  practice-context-tests.log. One initial synthetic setup failed because it tried
  to assess an interview before saving an answer; the corrected fixture saves the
  answer first. No application guard was changed to accommodate the fixture.

## Item 9: common free-practice steps

The direct API accepts an unspecified original question type, selects before plan
creation, maps selection errors to409 and generation errors to502/422, and includes
cards/freshness in responses. Durable batches require code/theory, create their plan
when queued, and keep worker errors/state and serialization separate. Preserve all
these contracts. First freeze them with focused contract cases. Then share only
selection and allocation/generation in existing free_requests.py; retain caller
validation, owner checks, plan timing, exception mapping and response construction.
Update moved monkeypatch ownership without changing existing assertions.


Verified on November 5, 2026:

- Added seven contract cases before refactoring: optional direct/required batch
  type, response envelopes, selection failure before direct plan creation,
  generation422/502/429 states after plan creation, and queued-plan persistence
  with sanitized worker failure. All seven passed on the prior implementation.
- Both callers now use select_free_request and allocate_free_request in existing
  free_requests.py. The direct caller still owns validation, selection-error409,
  runtime-owner recheck, plan creation, generation error mapping and cards/freshness.
  The batch worker retains its early plan and explicit asdict serialization.
- Differentially executed old archived/current direct and worker functions in 92
  typed/untyped, original/variant, random/topic, only_new, existing/new plan and
  injected-error cases. Lower-function bound argument values/defaults and call
  order, plugin-owner checks, returned structures and raised errors all match.
- Complete OpenAPI/dependency snapshot is identical, not just path counts. Two
  existing tests and the new contract cases change only monkeypatch/import targets;
  all their assertion ASTs are unchanged. Actual focused suite:151 passed in24.15s,
  Ruff and15 Node scripts passed, including response-loss/owner restart/carryover,
  generation quality/budgets and batch recovery. No external model was called.
- Evidence: before-free-steps.zip and hashes, free-contract-baseline.log,
  free-steps-before/after-contract.json, free-steps-comparison.json and
  free-steps-tests.log. A baseline fixture source-ID collision was corrected in
  the new test setup before its passing baseline; application behavior unchanged.

## Item 10: cancellation event ownership

Move the exact delegated cancellation listener from http.js to the start of
practice_queue.js. Keep the base template and script loading order unchanged,
retain the listener before the queue's abandonment listener, preserve POST/header,
row removal, bubbling notification, error text and button recovery. Extend the
existing Node queue harness to verify cancellation before moving it; no new state
machine or common recovery framework. Preserve all existing queue assertions.


Verified on November 5, 2026:

- Moved the listener's exact716 bytes to the beginning of practice_queue.js,
  before its existing abandonment/recovery listener. Original queue code and the
  base template retain exact bytes, including script loading order. Removed only
  the now-extra trailing blank line from the HTTP utility remainder for diff check.
- Extended the existing Node queue script before the move and verified the old
  implementation, then verified the moved listener: delegated target matching,
  POST/path/request guard, disabled button, row removal, bubbling notification,
  preserved draft, safe failure text and button re-enable, unrelated clicks.
  Existing abandonment/recovery assertions remain. All15 Node scripts pass.
- Shared entry also passed Ruff and63 focused Python cases in9.38seconds covering
  task carryover/cancellation, confirmation and rendered pages. No visual behavior
  changed. The legacy cancel route/listener is a preserved compatibility surface,
  not dead code to remove as part of the later cleanup.
- Evidence: before-cancel-event.zip, cancel-event-check.json, cancel-event-tests.log.

## Item 11: static model definitions

Move MODULES, its update, MODULE_GUIDANCE and BOUNDARY byte-for-byte to
core/model_definitions.py, retaining their original llm_config import surface.
Move the remaining fixed quality/JSON/correction/change-review protocol strings to
named constants in the same definition module. Keep runtime branching, concatenation
order, newlines, credential reads, settings and request-freeze semantics unchanged.
Capture all module default/custom frozen request bytes/hashes, feedback modes,
quality override, change review and reference-correction input branches before/after.
Existing frozen rows must replay unchanged after settings edits. Archive before edits
and run model/settings/budget/recovery/quality regressions, then the full shared entry.


Verified on November 5, 2026:

- Static MODULES/update, MODULE_GUIDANCE and BOUNDARY moved to model_definitions.py.
  Existing llm_config names remain importable and share the same objects. Four
  fixed quality/JSON/correction/change-review protocols moved to named constants.
- All static assignment ASTs are identical. All11 runtime function ASTs are
  identical after inlining the four extracted constants. default_prompts.py is
  byte-identical. No credential path, transaction or runtime branch changed.
- All11 module definitions and37 default/custom/legacy/special frozen variants
  match byte-for-byte: config_json, input_json, system prompts and stored hashes.
  Existing rows replay unchanged after settings/input edits. No external model
  or real settings were read or written for this capture.
- Initial one-off extraction mixed UTF-8 AST byte offsets with character offsets,
  causing an isolated syntax error. Recovered from the verified original archive,
  corrected offset conversion and CRLF normalization, then repeated byte/AST checks.
  No broken code was loaded into the formal service. Initial import lint retained.
- Shared entry focused result:101 passed in16.47seconds, Ruff and15 Node scripts
  passed. Final full shared entry:1085 passed in439.70seconds, including all eight
  real Windows launcher cases on synthetic services/temporary ports; Ruff and all15
  Node scripts also passed. No test stage or case was skipped in that final run.
- All1061 original IDs remain among1085 collected IDs. All728 original top-level
  test functions and their2696 assertion ASTs remain;24 new cases cover the runner,
  dependency contracts and free-practice boundaries. No assertion was removed.
- Final complete OpenAPI/dependency capture matches the pre-free-practice-step
  capture. All original archive hash checks and455 local documentation links pass.
- Actual final application review UI was also compared against an isolated copy
  with the original template/CSS at1440 and390 CSS-pixel widths using CDP. Canonical
  DOM/attributes, every element rectangle and complete CSSOM match; no outer
  overflow. Both PNG pairs are visually inspected and byte-identical. This closes
  the earlier ambiguity between native screenshot size and actual CSS viewport.
  Two scratch servers stopped, their PIDs confirmed absent, scratch page closed
  and Tabbit finish confirmed without forced cleanup.
- Built the final wheel using the declared temporary isolated Hatchling backend;
  all240 packaged app/scripts files match final source, including new modules and
  scripts/check.py, and exactly one reviewed sample exists. Python3.12.10 -I
  imports from the unpacked final wheel pass the actual install verifier (10 routes,
  all discovered assets/schema/sample counts). No runtime dependency environment
  was installed or altered. Fresh uv installation and hosted CI are unexecuted.

Evidence: before-model-definitions.zip, model-definitions-before/after.json,
model-definitions-comparison.json, model-definitions-tests.log, final-full-check.log,
final-test-integrity.json, final-contract.json, final-review-layout-comparison.json,
final review PNG pairs, final-documentation-audit.json and final-wheel-* reports.
Final packaging used the available global Python3.11 builder with
--ignore-requires-python only for artifact assembly; package execution verification
and all Python tests used the project's Python3.12 runtime.


## User-requested final residue cleanup: not executed

The user additionally requested removal of unused code/file residue before handoff.
No unrelated compatibility code was deleted. Removed the proven unused duplicate
sample in item6; the refactors removed their superseded declarations/flows and
Ruff reports no unused imports. The remaining candidates are generated synthetic
test databases/venvs, scratch code/unpacked wheels, staged READMEs and one-off
migration/browser programs; none belongs to the formal application/data directory.

- Prepared an explicit cleanup-plan.json:47 strictly bounded child directories,
  about4.67GiB logical size, and45 loose one-off/staged files. All targets were
  resolved under this isolated evidence directory and scanned for reparse points.
  Explicitly excluded baseline-fixtures/after-fixtures due their earlier refusal,
  plus the two useful built-wheel directories. All jobs/preview servers had ended.
- Archived one-off programs/staged copies and compact synthetic verification seeds,
  then read-back SHA-256 checked every archived source. Archives and their hashes,
  result logs, screenshots, original source archives and verification reports remain.
- Automatic approval rejected the PowerShell cleanup command with only
  `blocked by policy`. The command did not execute: no planned directory or loose
  file was deleted. Do not retry any of these deletions through a different tool.
- Authoritative pending list:maintenance/simplify-evidence/cleanup-plan.json.
  Result/limitation:cleanup-status.json. The earlier two refused directories also
  remain. This is not a claim that residue cleanup or space reclamation finished.
- Asked the user whether to hand off code while retaining this cleanup list or wait
  for their manual cleanup and then verify. Pending that answer, the broader goal
  is now blocked after three consecutive turns with the same unresolved refusal. No additional code change, test run, formal restart or publication
  is required for the verified eleven-item implementation itself.


November6 blocking audit: three consecutive goal turns retain the same automatic-
approval refusal, with47 directories/45 loose files still present and no user
disposition received. No deletion was retried. The second turn was no progress,
not a live-job wait. All eleven implementation items remain verified; only final
residue cleanup is unresolved. Set the goal blocked and stop automatic work until
the user chooses handoff with retained residue or performs manual cleanup.


## November6: user-approved handoff with retained residue

The user explicitly selected “先交付代码，保留清理清单”. Deliver the verified eleven-item
implementation and retain cleanup-candidates.txt, cleanup-plan.json, the remaining
files and all archives. Cleanup itself was not executed and no space reclamation
is claimed. The user's choice closes that pending disposition; it does not grant
permission to retry a refused deletion or load/restart/publish the formal service.

Final read-only audit confirms all240 packaged app/scripts files still match the
verified final wheel, both cleanup archives retain their recorded SHA-256, both
actual desktop/narrow review screenshot pairs remain byte-identical, the complete
1085-case/Ruff/15-Node pass log is retained, documentation-link audit has no error,
and the formal Git checkout is clean. Only handoff-status documentation changed;
no unnecessary test repeat, dependency install, application edit, commit or push.
All eleven planned items are complete with the explicitly documented hosted-CI,
fresh-uv-installation and formal-load limits. Overall goal is ready to complete.


## November6: latest user authorized formal integration

The user requested one manual-delete path and integration into the formal project.
Integrated140 copied/new files and the one previously archived duplicate sample
removal after checking equal Git bases and a clean formal checkout. Saved exact
pre-integration source bytes/hashes, a fresh full learning export and verified
isolated restore. The final wheel's new code successfully rendered9 major pages
against that restored copy without changing17 learning-fact table hashes.

Used the existing service.ps1 Stop/Start on8000 to avoid mixed source versions.
After load,9 formal pages are200,17 formal learning-fact table hashes and private
configuration hashes are unchanged, and integrity/foreign-key checks pass. No
real model/Feishu synchronization, Git commit or push occurred. The previous
full1085Python/Ruff/15Node validation applies to byte-identical application code;
formal-path focused checks are recorded in integration-20261106/formal-focused-check.log.

Reversibly moved49 disposable directories and45 archived one-off/staged files to
../every_DAY-simplify/maintenance/DELETE-ME-20261106, per the
fresh user instruction to provide one manual cleanup path. No deletion was retried.
Useful archives, logs, screenshots and wheel files remain outside the manual-delete
folder, with copies retained under the formal project's ignored maintenance path.
Prior cleanup plans and isolated-only status entries remain historical evidence;
this entry and IMPLEMENTATION_STATUS.md's latest section describe the current load.

## 2026-11-16 targeted simplification (S01-S03, isolated)

This batch starts from the current on-disk source, including uncommitted and
untracked code. The previous eleven items remain historical. The isolated
delivery keeps the original files, SHA-256 manifest, Git state, patch and
verification logs in its .evidence/ directory.

- S01 uses bind_test_runtime in both test fixtures. Each fixture retains its
  original connection lifecycle and cleanup.
- S02 moves the owned repair snapshot, single external call and diagnostics to
  repair_module_reply. Suggestions (S02a), interview feedback (S02b) and daily
  reflection (S02c) were migrated in that order with separate focused checks.
  The nine contract cases passed against the original paths before migration.
- S03 removes the unused direct python-multipart dependency and its lock entries.
  The fresh Python 3.12 environment, installed dependency metadata and registered
  routes are checked along with full regression and installation verification.

Delivery scope is the isolated checkout. Production source, live service,
private configuration and learning data stay at their existing state.
