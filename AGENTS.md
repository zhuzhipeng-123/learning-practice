# Learning Practice Project Instructions

## Summary

Build a local personal learning, practice, and review web app. Feishu owns original questions, source references, and source categories. This app owns learning facts and derived interview questions.

The authoritative design is `docs/original-learning-app-plan.md`. Do not treat that design as already implemented or tested.

## Offline closeout

October 14 authorized code-source alignment refreshed only the code Wiki root.
The reported DP sizing note is now a plain-text block with a new anchor; its old
question is `missing_pending` and excluded from new daily/free/catalog draws.
Preserve its frozen tasks, question identity and versions. The run remains partial:
seven code candidates need review and Agnes analysis disconnected (0/7 processed).
Do not describe that analysis as complete or silently approve candidates. Theory
sources and learning facts were unchanged. Section 10.2 of the implementation plan
records the backup, checks and updated inventory; no parser change was needed.

Use `starlette>=1.7,<2` for the corrected AnyIO portal import and install
`httpx2>=2,<3` in the development group for the supported TestClient transport.
Keep Agnes on the existing runtime HTTPX adapter; do not suppress dependency warnings.
Backup recovery must verify a frozen archive copy before extracting it and restore
only into a new directory outside the active learning data directory. Never replace
an existing destination or restore into the production data directory during a rehearsal.
Candidate audits are read-only. Preserve pending decisions and the user's choice to
keep the 20 candidates without reference text until their material is prepared.
The October 2 offline closeout passed 649 tests with warnings treated as errors.
A verified production backup was restored into fresh isolated directories and
opened with source and separately installed code: 624 questions, 875 versions,
593 verified media files, nine readable routes and clone-only reflection writes.
The original 15 fact tables and all candidate decisions remained unchanged.
Read-only candidate audit found 17 unique exact prompt/reference matches, 22 changed
texts and 20 blank references; these are review cues, not approved identity decisions.
The user explicitly deferred another formal theory Wiki alignment on October 2.
Do not run the prepared alignment script without a new authorization.
The user's separately confirmed dependency restart was rejected by automatic
approval before execution. The retained 8000 service remains healthy but has not
reloaded the new dependencies; leave that restart to the user without a workaround.

## September 19 review implementation

September 30 progress: C01-C12 are complete within isolated local acceptance;
the latest full regression has 642 passing tests with pytest 9.1.1, including rejection of
credentialed and malformed reference-correction source URLs and inert rendering
of invalid saved Feishu source links.
Backup export and verification apply the same 8,000,000-byte manifest limit;
verification rejects an oversized ZIP manifest before reading it into memory.
Malformed complete table cell content must fail backup integrity validation
with an ExportError, so the export API returns a recoverable conflict rather
than exposing an internal iteration error.
The HTTP guard admits the TestClient-only host only on a TestClient ASGI scope;
the real local listener accepts localhost or 127.0.0.1 hosts, not testserver.
Before selecting a new free-practice batch, retire expired daily/free tasks so
old pending work cannot hide today's only eligible original. This preserves an
interview already opened on an expired task; same-day replacement still ends
the replaced task's interview.
Model input budget failures return a definite 422 with the budget reason, not
an ambiguous server error; no new model job is retained for such a rejection.
The runtime restart guard compares application file contents as well as paths
and metadata, so same-size edits with restored modification times cannot write
learning data through a stale process.
Saved correction source links must follow the same HTTPS usability boundary as
new correction writes; a zero port or Unicode whitespace remains inert in the
browser even if old data contains it.
A Docx registration must verify that the URL token matches the inspected
document token before it creates or updates a source. Initial configuration
uses the same identity rule. An inspection mismatch is a Feishu-read failure,
not a user-input validation failure.
Rollover retires expired daily and free-practice tasks without ending interviews
that were already opened on them. Later interview answers and code assessments
remain saved evidence but cannot reactivate the retired practice task; history
labels those assessments as interview work and keeps their saved view reachable.
Practice and interview views render only valid HTTPS correction sources as
clickable links; unsafe historical links show a repair prompt instead.
The source page renders a saved Feishu URL as a link only when its address
passes source URL validation; invalid historical or restored URLs remain
visible as source records without clickable original or coverage links.
Explicitly registering a corrected URL for the same inspected document, type
and identity repairs an invalid saved address without changing the source ID.
An explicitly confirmed standalone Docx owns its own alignment even while a
Wiki tree still lists it as a member. Full-source alignment includes that Docx
once, and the parent Wiki tracks membership without syncing it twice. Its
question categories come from its own headings, not a stale parent Wiki path.
Before migration v18, the provenance table is absent; treat that old state as
unconfirmed rather than failing a source read.
The same explicit registration refreshes a valid saved address after the new
URL passes inspection. Keep the same document identity and reject Wiki scope
replacement or narrowing before changing the saved URL.
The source page offers an invalid-record repair button that preselects the
existing question type and reading identity in the registration form.
Source registration reports validation, Feishu-read, database-busy and
unexpected application failures by their actual stage. A malformed inspection
response without a document token is a read failure and cannot register a source.
Pending identity candidates show the existing question's current prompt and
category for a human decision. Keep question and source block IDs in request
values only, not visible option labels or candidate descriptions.
Each candidate links to its original Feishu document and encoded block anchor
only when the saved source URL passes the same validation as source links.
Invalid saved URLs show a repair prompt instead of a clickable address.
Candidates with blank or whitespace-only reference text show a visible
reference-state marker and explain that model scoring cannot make a
definitive judgment from absent text. This notice does not itself decide
whether such an original question may be published.
Distinguish blank reference text with no reference material from a reference
that contains archived image/table material or material still awaiting archive.
For ordered content, a media/sheet/table node without its matching archive
record counts as incomplete material.
The saved material status is a review cue, not a fresh byte-integrity check;
none of these cases may be described as model-scorable from absent text.
Repeating an already completed candidate rejection returns the original
rejected outcome without changing its decision time. Rejecting an approved or
unknown candidate returns a clear conflict instead of an unhandled error.
Candidate approval stores its first identity choice and result atomically in
the existing idempotency ledger. Replaying the same choice returns that result;
changing between an existing question and an independent new question must
return a conflict without rebinding learning history.
The source page retains an uncertain candidate approval or rejection request
with its original action and identity choice. After refresh, offer an explicit
retry of that frozen request even if its decided candidate is no longer in the
pending list or on the current page; a newly selected identity cannot replace it.
Definite rejection releases the pending request so the user can correct it.
Retain a recognizable old Wiki root's scope and reject silent narrowing or
replacement by a different Wiki token.
An optional initial source configuration with invalid JSON or shape must not
prevent the app from opening saved learning data. Surface a visible warning on
pages and a 422 for manual bootstrap; after a corrected bootstrap succeeds,
clear that warning without changing existing source records.
The source page offers a retry button for the local configuration after the
file is corrected. It registers sources only; it does not start Feishu alignment
or reload the page automatically. An uncertain response must direct the user
to check the current source list before retrying.
Validate every row of the optional initial source file before inserting any:
reject invalid Feishu URLs and duplicate source or document IDs, including a
source ID already assigned to another saved document. A bad file
must leave saved records available and show the same repair warning. This is
local validation: a Docx URL token must match its configured document ID, while
a Wiki URL's target document still requires Feishu inspection to verify.
Also reject a configured document ID already saved under a different source ID
and a saved source with a different question type or reading identity before
inserting any configured source, so bootstrap cannot report partial success.
The production learning database was backed up and migrated from v15 to v18 after
explicit user authorization. Real Feishu sources were first inspected read-only;
sync rehearsals wrote only to isolated backup copies. Two separately authorized
theory Wiki alignments have now run on the production database after verified
backups. Each run ended partial because one different document hit a SQLite
write lock; across both runs every current document synchronized at least once.
The document that failed on the second run still matches its last successful
remote revision by a separate read-only check. Agnes analyzed 38/38 and 31/31
candidates in the two runs with no final analysis errors; its suggestions still
require human review. No material downloads failed. The production database has
624 questions and 875 versions; old learning facts and versions were preserved.
The latest verified export contains 593 archived media items. The first lock was
at initial transaction entry, the second at publication entry. Local code now
serializes source write transactions while keeping remote reads concurrent;
the new regression passes, but production has not rerun with that final fix.
Any additional production alignment requires separate authorization. The
actual daily service was backed up and restarted on October 2 after explicit
user authorization. The project launcher now owns port 8000; health, nine entry
routes and eighteen referenced static assets passed actual HTTP checks. The
fifteen learning fact tables were identical before and after restart and page
inspection. Tabbit verified the six main pages, navigation and collapsed source
panels, with no script errors, failed requests or whole-page horizontal overflow
at 390 pixels. This was read-only acceptance: new production learning writes
and model calls were not exercised. The settings backup-verification button
passed against the new archive, and the real listener rejected the TestClient
Host with 400 and rendered a usable HTML 404 recovery page. The earlier isolated
launcher denial remains historical; after explicit authorization, a fresh
isolated service passed actual browser checks of the main learning actions,
response-loss recovery, eleven independent settings and backup verification.
Feishu and Agnes were local fixtures. Editing Today preferences after a lost
save now keeps the recovery button visible; both lost-response and failed-page
reads have a Node regression, and the real browser recovered the original batch
while retaining new preferences and the reflection draft. The final regression
remains 642 Python tests and nine Node groups. The production service was backed
up and restarted again under the existing authorization after this final fix;
nine entry routes and eighteen static assets passed, the latest Today script
matched disk, and all fifteen fact tables remained unchanged. Production
learning writes and fresh external calls remain untested. The user chose to
retain the twenty candidates without
reference text until references are filled and publication is reviewed. All
fifty-nine pending identity candidates remain undecided.
An isolated real-source tree rehearsal completed 39 theory documents with 33
complete and 6 partial. A concurrent rehearsal of both Wiki roots and the explicit
Docx completed 41 documents with 34 complete and 7 partial, 45 pending candidates,
and no document, stage, or material failures. Model analysis was replaced by a
local stub in both rehearsals. A busy intermediate alignment-summary write may be
deferred without failing the whole run, while final persistence remains required.
Connection failures belong to their document result and must not discard other
completed documents.
The source page lists eligible published questions with bounded search and
pagination, and both it and question history can change classic-interview flags;
the daily practice page keeps its focused actions. Classic flag changes use a frozen
request key and observed state, so replay cannot overwrite a later choice.
An explicitly supplied interview question without a saved reference may start
and continue its own session, but derived questions with no reference text do
not enter the automatic published-question catalog or classic interview pool.
When the review or classic pool is empty, offer an explicit original-question
choice before creating any interview session. Recover an uncertain original
request with its frozen key and payload.
A new interview may reuse an unfinished daily or free-practice task only on
that task's Shanghai plan date; older tasks retain their saved state but cannot
receive a new interview answer. Explicitly opened existing interview sessions
remain continuous across dates.
An interview must not complete a task while the task has an unsubmitted
practice attempt, including when that attempt starts after the interview
session opens. Keep the draft and return a recoverable conflict; random
interview pools should skip those questions when another choice exists.
The current local repair queue is C01-C12 in section
10.2 of `docs/project-review-and-implementation-plan.md`, with reproduction steps,
scope and acceptance contracts in section 11. `docs/implementation-prompt.md` is
the current one-batch execution prompt. This handoff originally recorded confirmed
defects; the historical B batches remain historical evidence. When
the user requests execution, finish one C batch at a time and maintain progress
in section 10.2. Section 11.5 contains future suggestions, not authorization to
expand scope. Do not rerun B4 or operate live learning data as part of this queue.
C01-C09 passed local synthetic verification. C02 adds SQLite
v17 to retain native-table source dependencies through complete sync and migration;
the production database was not migrated during C02 and was later upgraded to v18
after separate authorization. C03 keeps
backup export within the same finite entry-count and uncompressed-size limits used
by verification, and verifies the staged ZIP before delivery. C04 verifies existing
media and Sheets cache bytes before reuse and repairs corruption through an atomic
replacement; failed replacement remains incomplete. C05 restores a pending mastery
save with its frozen request while retaining a newer unsubmitted choice in the tab.
C06 restores a pending source-alignment request with its frozen note and key, while
keeping later note text as a separate tab draft. Status reads do not dispatch work.
C07 preserves newer unsubmitted daily targets and document choices when an older
saved batch is recovered. It updates the visible saved tasks and batch key, and
offers a read-only latest-batch action if another tab already replaced that batch.
C08 takes Today targets and theory document scope from the latest explicitly
confirmed daily batch even when another workflow created today's shared empty
plan; the same preference source is used by the page and omitted-scope draws.
C09 includes submitted theory "explicit unable" attempts in bounded interview
learning history with their original mastery level and attempt evidence. Later
level-only edits are not presented as new answers; newer submitted answers take
precedence. New direction and follow-up requests receive this context, while
existing frozen model requests remain unchanged. C10-C12 are also complete in the
local synthetic scope; see section 10.2 for their evidence and limits.

The user requested a review and a staged implementation handoff, available in
`docs/project-review-and-implementation-plan.md` and `docs/implementation-prompt.md`.
These documents distinguish explicit user requirements, proposed defaults, verified
defects, and untested experiments. Section 10 is the authoritative implementation
progress record. Local implementation is complete for B1-B8. The B4 real-model
comparison used synthetic data and retained option A because assisted modes could not pass
the smoke contract reliably. These documents do not authorize live
data changes. When the user requests execution of that handoff, its explicit
September 19 targets supersede the conflicting older daily auto-draw and heading
rules below for the corresponding batch; preserve unrelated contracts. Update the
affected active rules when implementing each batch rather than retaining contradictions.
Expanded model involvement in alignment is conditional on the documented comparative
experiment; retaining rules or optional assistance is an acceptable outcome.
Keep execution progress in that plan instead of creating another phase report.

Latest user clarification (September 21): the Today theory scope is the individual
descendant-document level under the Wiki root named `八股`. The outer Wiki root is not one
global switch. Users may exclude those individual documents, not headings, modules, or
questions inside a document. Keep the internal heading tree for parsing, provenance, and
alignment, but do not expose it as daily scope controls. Existing fine-grained saved scope
collapses to its containing document when the user next confirms a batch. The daily page
shows compact document choices; unavailable documents stay in a secondary collapsed region.
This clarification supersedes the older parent/child checkbox and module-quota UI rules.

Latest homepage layout clarification (September 21): show the daily learning footprint
immediately below the page heading and expanded by default. Keep the daily practice and
planning workflow in the middle. Put the personal/model daily reflection at the very end of
the Today page and expand it by default. Both regions may remain collapsible after their
initial expanded state. This supersedes older rules that put both regions together or placed
practice before the footprint.

The B4 experiment runner is synthetic-data only. Any future real B/C rerun requires explicit
authorization and one named stage per invocation. Preserve the 40-attempt cap,
60-minute soft budget, frozen fingerprints, atomic checkpoint/resume behavior, and
smoke/development/holdout gates. Count failed and rate-limited network attempts.
Do not mark a run ready for human decision until repeat-1 and repeat-2 also finish
and produce a stability result. The September 21 experiment stopped at smoke after
bounded format correction still produced invalid evidence bindings; keep deterministic
rules as the active alignment path unless a future separately authorized experiment passes.
Missing image, native-table cell, or Sheets grid content can never be reported as a
successful model material check. Program metrics inform but never choose A/B/C.

B1 keeps source-report change keys and whole-tree aggregation in one shared contract,
including `excluded`. Failures after discovery retain completed document results and
are reported by their actual stage instead of being added to directory-read errors.

September 21 reliability remediation: alignment status reads are side-effect free;
single-process startup alone releases interrupted queued/running alignment runs, and a
worker must conditionally claim a queued/recoverable run before doing external work.
Model jobs use a stable execution id, heartbeat lease and persisted 60-minute adoption
deadline. Every intermediate response, repair audit and final learning write must verify
the current execution owner. This guarantees at-most-once result adoption, not exactly-once
external model calls; recovery may repeat a provider request. Keep the documented single
application-process boundary. `lark-cli` stdout and stderr must be drained concurrently with
an enforced per-stream limit, timeout and child-process cleanup rather than checked only
after unbounded collection.

## Stack and structure

- Python 3.12
- Keep the dev test runner at pytest 9.0.3 or newer within major version 9;
  the former 8.4 pin has a published UNIX temporary-directory advisory.
- FastAPI with Jinja2 templates
- Small amounts of plain JavaScript
- SQLite with versioned migrations and foreign keys enabled
- `app/adapters/`: external process and HTTP boundaries
- `app/parsers/`: Feishu block parsing and confirmed bindings
- `app/services/`: business transactions
- `app/storage/`: schema, migrations, and database access
- `tests/fixtures/`: small sanitized source and failure fixtures

## Repair and verification conventions

- `LEARNING_DATA_DIR` selects the local data directory; tests must always use a temporary directory.
- Load the project's ignored `.env` without overriding explicit environment variables.
- Keep fixtures out of live synchronization. Confirmed bindings describe boundaries, not frozen text.
- Use the current-version pointer, never wall-clock ordering, to determine current question content.
- Existing databases must migrate transactionally, with a backup before schema changes.
- Remote services are replaced by local fakes in automated tests. Never use real learning data.
- Browser and Computer Use verification are authorized for this repair; combine UI checks with isolated service/API tests.
- Daily and free allocation use the published local pool immediately. Source alignment runs only after an explicit alignment button action, in a deduplicated background job. Never hold a database transaction during remote calls.
- Wiki sources are recursive roots, not single documents. Enumerate every descendant with explicit pagination completion; retain each document's full Wiki path. A failed/partial tree traversal cannot prove document removal. Report document discovery, unsupported types, failures and model analysis separately.
- Before reconciling a Wiki tree, verify the returned root token matches the registered URL and its Docx identity matches the saved document. A child from another Wiki space makes traversal partial; do not admit it into the source tree or infer removal from that branch.
- A document explicitly registered as a Docx keeps its own source entry if an
  unrelated Wiki root later stops listing it. Missing Wiki membership must not
  disable that independent Docx source or redirect its next alignment to the
  former parent. Only active members belong to a root's alignment status.
  Explicit re-registration after document inspection can re-enable a source
  disabled by an older version; content availability still requires alignment.
- Persist whether a source was explicitly registered or discovered through a
  Wiki tree. When migrating old child Wiki entries whose origin cannot be
  proved, retain an ambiguous state. A complete parent tree that stops listing
  an ambiguous child pauses its questions instead of claiming deletion; the
  source page offers explicit registration to confirm an independent entry.
  A discovered or ambiguous child with no Wiki tree of its own may be explicitly
  registered as the same inspected Docx without changing its source or question
  identities. Its individual alignment remains available while the old parent
  membership is awaiting reconciliation; a whole-source request selects the
  parent only until that membership is updated. Newly discovered children retain
  the two-complete-read removal rule.
- A Docx block may have only one parent link in a complete source tree. Repeated child links make provenance ambiguous and must fail synchronization before publishing or changing learning facts.
- All snapshot publication paths, including local reparse, must reject cyclic block graphs before moving the current-version pointer.
- A verified Docx source may upgrade to the same document's Wiki root without changing its source identity or learning history. Re-registration of that root is idempotent; conflicting type, identity, or another Wiki root must be explicit errors. An explicitly owned Wiki root cannot narrow to one Docx; the confirmed child exception above does not change that rule. Discovery under another root must not overwrite a source's registered entry scope.
- Theory module quotas follow the source heading tree with one expandable root. Explicit new batch draws may retire unfinished daily tasks, including started tasks; never overwrite submitted answers or change their frozen versions. Synchronization alone cannot edit plans.
- Heatmap intensity counts distinct submitted main tasks per Shanghai date; viewing pages and model-only turns do not count. Day details group the day's latest task answers by code self-assessment or adopted theory assessment, including pending and unknown, and link to protected answer/dialogue views.
- Use Agnes as the only model service for all modules. Preserve independent editable prompts and existing request snapshots.
- Repair work is not complete until its regression checks pass; keep README and status reports factual.
- Model evaluation, interview follow-up, interview feedback, daily reflection, source boundary analysis, and topic selection have separate editable prompts and model selections. Keep the Agnes credential in ignored local configuration, never SQLite or exports.
- If a verified reference explicitly says its information cannot determine the answer, do not adopt an automatic scoring verdict without a version-bound human correction. This conservative guard may require manual evaluation for a reference that discusses uncertainty as part of a valid answer; model output alone cannot establish reference sufficiency.
- Settings shows task-specific default prompts as role, input, steps and boundaries, with the fixed output contract readable separately. Do not replace a user's saved prompt automatically; only an explicit edit and save affects new requests. Existing frozen model requests retain their earlier prompt snapshot.
- The credential name is exactly AGNES_API_KEY; do not introduce a shared ambiguous API_KEY alias.
- Support Agnes through Chat Completions. Never silently fall back to a different model service.
- Persist the exact prompt and model configuration used for a model job so later edits do not rewrite its audit history.
- Re-evaluation creates a new job for the same saved attempt with the current settings; retries retain their snapshot. Preserve human adoption and never duplicate learning completion.
- Persist the Agnes cooldown after HTTP 429 across modules in the same database. Honor Retry-After and require explicit retry after the wait.

## Fixed business rules

- Pending source candidates show the true total and cursor pagination; resolving earlier items must not hide later ones. Model-assisted selection partitions the entire eligible pool by serialized input and output budgets, freezes every partition and setting before calls, and only returns the union after all partitions succeed. Same-key retries keep the original pool and reject changed criteria. Before allocation, compare matched source versions with the frozen selection; reject source changes rather than applying old matches to new versions.
- Never silently drop long variant sources or truncate source-analysis references. Keep full text when it fits, group analysis by actual JSON budget, and explicitly report a single oversized input without calling a model. Variant input and empty results remain stable across retries. Resource ceilings are centralized; this repair does not change the agreed review criteria or per-request token limits. Processing the full pool can require additional calls; show partition progress. Statistics labels must state their time window.

- Free Practice entry requires an explicit confirmation under the current entry contract. Persist a separate confirmation record when accepting a new batch request. Legacy batches and replayed legacy requests must not silently become confirmed. Entry restores only confirmed batches for the current date, including their progress and recoverable failures. Automatic next-day local draws may inherit only confirmed settings; never bootstrap them from unconfirmed history. Keep submitted facts and review records. The existing draw/generate button is the confirmation action; do not add a redundant confirmation dialog.
- A failed free-practice batch retains explicitly typed model-job, input-budget and idempotency messages, but an unexpected worker exception, including an untyped ValueError, must not expose its raw text in the batch status returned to the browser. Keep full diagnostics in the local service log and offer recovery with the frozen batch.

- Latest September 19 rule: once the user confirms practice, Today and Free Practice restore the same day's accepted batch and progress after refresh, closing/reopening, navigation, browser back/forward, and service restart. Page reads, focus, polling, and editing next-batch preferences must never redraw it. Use the server's Asia/Shanghai date; expired tasks do not carry into the next day, while submitted facts and review membership remain. On first opening a new day, prefill the last confirmed daily preferences but create no daily tasks until explicit confirmation. Never automatically run topic selection or variant models. Code and theory retain independent free batches. The Autumn entry still does not restore an old session list; explicitly opened sessions retain continuous conversation and safe request recovery. Keep /history redirected to Review and do not restore a standalone History module.

- Audit repair acceptance: every accepted free request key, including a request deduplicated to another running batch, must recover its original batch. Late browser responses may clear only their own request key. Manual assessment retries preserve their original result and must not replace a newer adoption. Older code attempts cannot silently replace a newer active review basis. Interview drafts must remain separate even when a tab inherits sessionStorage. Review previews use stable session/turn identity and bounded frozen context. Code references include embedded Sheets or report an explicit parsing gap. Day-detail scopes match the task origins used by the heatmap. Provide export and isolated verification actions in the existing settings page.

- Latest user rule (September 13): daily and free practice retain only the current explicitly drawn batch. Successful replacement retires earlier unfinished tasks, including started but unsubmitted work; expired daily/free tasks do not carry across days or appear in History. Keep review membership and submitted learning facts. Review has distinct code and theory modules. Failed generation does not publish partial tasks; exact retries recover the original batch without replacing a newer one. Explain local draws versus model generation and restored batches. Stale practice submissions must explain retirement in Chinese and guide the user back to the current batch.
- Active interview pages reconcile outstanding follow-ups through read-only status checks after navigation or lost responses. Completed replies resume automatically without another model call; failures require explicit retry. Startup releases orphan model jobs; expired follow-up leases must remain explicitly recoverable. Preserve newer drafts and reject writes based on stale conversation revisions.
- New code question quality checks require concrete example evidence, including a quoted input, independently computed result and consistency decision. Preserve legacy request contracts and do not describe model checks as guaranteed correctness.

- Autumn interview practice is a continuous conversation: active sessions show the user's saved answers and interviewer questions without exposing hidden references or feedback. Archived answer-bearing views still record exposure. Sending an answer may continue the interview, but model failure never loses or duplicates the saved answer. Bind new answers and follow-up requests to the observed conversation revision; retries recover the original result and stale new writes must be rejected.
- Interviewers adapt to the actual conversation: clarify uncertain claims, probe evidenced mistakes, ease difficulty when the learner is stuck, and explore related untested areas without repeatedly trapping them on one question. Bounded learning-history context is evidence of recorded practice only, never proof of knowledge or ignorance. Preserve custom prompts and frozen requests; enforce the conversational contract for new jobs. Bound long model contexts, disclose omissions, and retain complete dialogue locally.
- Interview drafts must be isolated between browser tabs. New feedback must cite exact user-authored evidence for each observation; interviewer explanations cannot be attributed to the learner. Corrections cite both earlier and later user statements. Mark unanswered questions separately, retain rejected model output, allow one bounded evidence repair, and preserve legacy frozen feedback contracts.

- Browser usability acceptance must verify the actual serving process, not only a separate test server. A running process whose application files changed must reject new operations with a clear restart-required response, before any learning mutation. Page errors must render a usable HTML recovery page; API errors retain structured JSON. Check each visible action family using isolated data and label external-service mocks separately.
- September 13 audit repair: migrated source bindings are historical only. Restoring a retired anchor requires an explicit identity decision; old documents cannot overwrite or remove a question owned by its new source. Content containers must preserve their descendants and parsing gaps must not be reported as complete references.
- Generated references use version-bound verification, distinct from model quality checks. Unverified model references cannot automatically determine assessments or valid review passes; explicit human assessment remains available. Visible review previews count as answer exposure for the derived question on confirmation.
- Review actions from a saved task use its frozen version. Conflicting active review bases require explicit choice. Changing an already collected question must create an auditable version, never silently ignore edits or overwrite old question/answer snapshots.
- Review lists keep frozen plain-text prompts visible immediately and load structured prompt materials only as their questions approach the viewport; opening a long list must not request every question's materials at once.
- If structured prompt materials fail to load on Review, Practice, or Interview, keep the frozen plain-text prompt visible, identify that images or tables may be missing, and offer a retry for the same frozen version. A failed archived image load also needs an explicit gap and retry, including inside a table or a legacy reference view.
- Historical version materials without `ordered_content` still render their complete image and sheet/table records in the appropriate prompt or explicit reference view; missing entries show a gap. Do not load reference materials before the user's explicit reference action.
- Before either frozen task or question-version media route serves a typed media/Sheet archive, compare the file with its saved SHA-256. A mismatch or missing digest must fail visibly and must not record a new answer exposure. Legacy path-only records remain readable but cannot be claimed as integrity-verified; source alignment may repair current archives, while retired versions may require a valid backup.
- Keep the archived file path and digest validation shared between task and question-version media routes; each route retains its own answer-exposure decision after validation.
- C01 local behavior: when a frozen practice version conflicts with the active review round, code/theory unable submissions and the theory review button offer keep-existing or use-current choices. A choice carries the observed round ID; stale decisions are rejected. Keeping the old round still saves the current unable fact and its version-bound mastery without review credit; switching ends the old round while retaining its passes. Original request replays return their saved result without changing a later decision.
- Plan edits, personal reflections and knowledge edits persist request keys and payloads transactionally. Recovery replays the original result without reverting later edits; stale new edits must be distinguished from retries.
- Version-bound source corrections must be available in reference views and new evaluation snapshots. Retried jobs retain their original evidence; re-evaluation may use newer corrections. Daily reflection context retains each answer's actual question across midnight, and late stale reflections do not replace current ones.
- Export verification checks all complete media references in the frozen database, including historical versions and candidates, not only files that happen to exist in the media directory.
- Backup archives exclude in-progress `download-*` directories and `archive-*` staging files from the media directory; complete database references to missing media still fail verification.
- Export verification requires the database SHA-256 recorded by every project-generated backup; a missing or malformed database digest cannot be called a verified backup.
- Export verification requires the recorded learning fact counts. Backups from schema v12 onward must cover every fact table; earlier backups retain their original seven core counts. Missing, partial, or invalid counts cannot pass verification.
- A verified backup contains only its database, manifest and media named by that manifest. Unlisted archive members cannot be reported as verified.
- Backup member and media paths must use canonical relative POSIX form; aliases such as `.` and repeated or dot path segments cannot pass verification.
- Backup downloads carry a browser-persisted request key. A lost response or restart must recover the same completed ZIP; concurrent retries with that key cannot create extra backups. An explicit new download after recovery uses a new key.
- Before replaying a completed backup download, verify that saved ZIP again. A corrupt saved file is rejected and preserved for diagnosis; recovery must not serve it as a successful download.
- Adversarial acceptance uses varied synthetic topics and payloads, including wrong question/answer pairs, edited references, stale requests and reordered source results. Runtime behavior must not depend on fixture titles, fixed technical answers or tests' expected output strings.
- Reference verification is immutable per version. Migration v12 withdraws only legacy adopted automatic assessments of unverified derived references, retaining evaluation/answer history and recomputing affected passes. Human assessments and independently verified versions remain intact.
- Evaluation distinguishes reference sufficiency from answer correctness. When a model declares the reference insufficient or contradictory, a scoring verdict must be rejected. An unsupported guess is not evidence that the supplied reference can establish the correct answer.
- Version editors and source-correction editors are explicit answer views. They must record exposure, reject stale new edits, and preserve original request results on replay. Model retries keep their frozen reference corrections in both generation and quality-check requests.
- A pending version or reference-correction save must offer recovery after page reload. Replay its original key, method, path and payload; keep later reference-correction text as an unsubmitted draft in the current browser tab, including across reloads.

- Direction suggestions and model reflections may receive at most one format correction per attempt; retain the rejected output and correction instruction in the request audit. Reject internal identifiers and double-escaped line breaks in reflection prose. Reflections use primary answers, questions and adopted evaluations, not earlier model summaries. Mark unanswered interview questions explicitly; unverified generated references are not feedback scoring rubrics. Render model Markdown tables with safe DOM nodes, never HTML execution.

- Recover uncertain requests with their original key and payload, preserving newer drafts. Model errors must distinguish completed failures from in-flight requests and cooldowns; never discard a running request solely because its HTTP status is 409. Completed evaluations and code self-assessments must update the visible state and survive reload.

- Every model-generated practice question, interview opening, and follow-up must retain a corresponding reference answer. Keep answers hidden until an explicit reference view; generation and quality checks do not count as learning or answer exposure.
- Structured model modules request JSON transport mode. Distinguish malformed JSON from truncation; never silently repair substantive content or accept incomplete question/answer pairs.
- Before publishing generated question/answer pairs, run a separate bounded quality check for requested scope, question-answer alignment, factual soundness, examples, and code completeness. Treat source notes as evidence to examine, not infallible truth. Permit at most one quality-driven revision, then reject with a recoverable reason if still unsuitable. A parent job retry runs a new quality check with the first check's frozen model and prompt; preserve earlier check evidence. Persist generation and checking provenance; never claim a model check guarantees correctness.
- Audit quality with unrelated-but-keyword-matching answers, ambiguous examples, false source claims, missing answers, and genuine model calls on isolated data. Do not hardcode particular topics or blacklist words to pass the examples.
- Independently verified source corrections belong in a separate version-bound `reference_correction` record with cited sources. Supply them to generation and checking without rewriting Feishu snapshots or saved attempts. A source version change must not inherit an old correction automatically. Keep corrections in database exports and model request evidence.

- Free code and theory practice are independent panels with their own source, mode, description, count, status, and retry controls. An operation may only lock controls that share its business object; unrelated work remains available.
- Saving a personal reflection or daily plan updates only that region. Daily inputs may be unapplied while the saved task list stays visible; never clear another region's draft or request by reloading the whole page.
- Persist free-practice batches, their frozen request, and results in SQLite. Restore today's accepted batch on entry without creating another batch or calling a model. Poll that batch while it is running; uncertain requests remain explicitly recoverable with their original keys. Editing settings within the current page must not erase the visible current result.
- Free generation runs in a bounded background executor with separate database connections, no remote calls inside transactions, and at most one active batch per question type. Retrying a failed or interrupted batch reuses its original request and model snapshots, while that batch remains current on the same date; expired batches cannot be resumed.
- Frontend acceptance must exercise delayed simultaneous code/theory generation, navigation while pending, completed-result restoration, failure and response-loss retries, cross-tab deduplication, independent form edits, and narrow layouts. Inspect shared statuses and whole-page reloads in other workflows too.

- September 12 review repair: original free draws always use never-submitted originals; generated variants remain a separate explicit option. Daily base goals and extra practice remain separate.
- Browser API requests have a finite total deadline including response-body reading. A timeout is an unknown outcome, never proof that a mutation failed; retain the original request for safe recovery and release the relevant controls.
- A failed validation must allow editing and resubmission. Unknown network outcomes retain the same payload and request key. Local browser drafts are not learning facts.
- Reading a daily reflection is not answer exposure. Only explicit answer/reference/answer-bearing history views apply the 24-hour rule. Compare timestamps as absolute instants; the review page hint and valid-pass decision must use the same elapsed 24-hour window, including across daylight-saving changes.
- Review entry reuses same-basis tasks. Daily and free-practice tasks are reusable only on their plan date; review-origin tasks remain reusable across dates. When another usable version is already pending, show the existing task and explain the basis conflict; never silently replace started work or create a duplicate pending task. A prior-day uncertain review request keeps its original idempotent result and gives a Chinese next-click instruction when its key cannot be used for today's request.
- Interview follow-ups can be previewed, edited, explicitly confirmed into review, and traced to their session and turn. Model-derived references remain visibly unverified.
- Acceptance includes ten simulated Shanghai learning days in isolated storage, source changes/failures, reflections, review, restored backup, and browser retry/draft checks. Never claim fixture model responses validate real model quality.
- Daily and free activity heatmaps keep their separate scopes. There is no standalone History module; per-question records remain accessible from Review, including ended and superseded review rounds.
- Review lists page active and historical code/theory rounds independently in bounded groups, retain total counts and mastery filtering, and keep historical sections open after paging. Listing and navigation alone do not expose answers.
- Within each mastery group, active review rounds keep their existing oldest-first order; ended rounds show the most recently ended first, using the start time only for legacy rows without an end time.

- Continuous synchronization is core functionality, not a one-time import.
- Task completion, adopted assessment, and review membership are separate states.
- A code answer of "cannot solve" completes the task and automatically enters review.
- Theory questions enter review only after an explicit user action or instruction.
- Free practice accepts a topic description or uniformly samples eligible never-submitted originals; pending tasks are excluded. Models identify a candidate pool, then code randomly samples and persists tasks.
- Local original-question filtering matches the requested text against the current prompt, reference and category uniformly. Do not add topic-specific synonym lists; description-based matching belongs to the existing model selection path.
- Free practice may explicitly generate variants from eligible original text. Store variants as derived questions with frozen source-version and model-job provenance; never add them to the Feishu original pool. Keep references hidden until requested. Generation failures must not create partial tasks. Daily and free activity are counted separately, and free tasks never increase daily targets.
- The current daily batch persists until explicit replacement or day rollover. Synchronization cannot redraw them, increase their target, clear completion, or change an in-progress attempt's version.
- Preserve question identity and learning history across content changes. Important changes require a new review basis; old passes cannot silently validate it.
- Source removal never deletes learning facts. Network, permission, pagination, parsing, or identity ambiguity never proves deletion.
- A review round exits only after at least five cumulative valid passes and `last_valid_pass_at - first_valid_pass_at > 604800` seconds. Failures do not reset prior passes.
- One interview main question is one task. Follow-ups do not increase the target. Derived questions are isolated from Feishu deletion logic.
- Save an answer before model evaluation. Model failure leaves it pending and must not duplicate completion or valid passes.
- User and model reflections are separate. Model claims must cite actual records and must not invent unseen code defects.
- Place the expanded heatmap at the beginning of the homepage and the expanded personal/model reflection at the end; list code and theory practice separately. Model reflection covers successes, weak points and pending assessments with question/session context, without revealing answers.
- Interview entry accepts a direction or model-suggested directions, with optional job focus. Also offer one-click review deep dives and classic questions without requiring a large question-bank selector.
- Homepage practice lists and progress reflect saved base code/theory targets only; extra practice belongs on its own pages. Free practice has separate code/theory draws and restores the same-day accepted batches. Old unfinished free tasks are retired after explicit replacement or day rollover. Changed inputs are unapplied until saved and never redraw a confirmed batch merely by navigation.
- Theory H1/H2 headings are modules. H3 is normally a question; an explicit-question H3 remains the question when its answer starts with H4-H6. Only a non-question H3 may become a container. H4-H6 are interpreted from context, so a question-like deeper heading after an empty container may be a question while a deeper heading inside an H3 answer remains reference structure. Ordinary paragraphs are reference content. Exclude incompatible legacy non-heading questions from future allocation without deleting tasks, versions, or answers.
- Code questions require a current H3 anchor. If a confirmed code anchor changes to another heading level, retain its history but exclude it from allocation until the source again contains a valid H3 question.
- Alignment accepts an optional user change description, retains it in the run report, and supplies it to model review. The description never proves deletion or replaces complete source discovery.
- A native-table attachment is part of the owning version's material closure. A pending, failed, or missing nested attachment keeps the version incomplete, blocks allocation, and renders an explicit gap instead of an empty cell.
- Local theory reparse may reuse historical archived materials only for the same source, block kind/token, and current frozen dependency digest (or the identical snapshot when no digest was recorded). Verify every file hash and nested table/sheet structure before reporting complete; insufficient evidence remains pending and requires explicit remote alignment.
- Default screens show learning outcomes, not API JSON, internal IDs, or service configuration. Keep independent editable prompts in collapsed sections with purpose and output-budget rationale. Rollover refreshes clean pages on local-day change; dirty forms must retain text.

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
- Convert timestamps through `app.services.learning_clock` for local-day behavior. SQL must not assume a fixed `+8 hours` offset.
- Delete code only after repository-wide reference checks and relevant regression tests show that it is not part of the current application or compatibility surface.

## Commands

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
uv sync --dev
uv run pytest
uv run ruff check .
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Delivery order and verification

Implement P0 through P6 in order as defined by the design. P1–P3 must form a reliable vertical slice before P4–P6. Every phase report must include actual checks, failures, remaining limitations, and a Chinese commit-message draft.

Do not claim a phase complete when required permissions or acceptance checks remain blocked. Do not run `git add`, `git commit`, or `git push` without explicit user confirmation.
