# Business Rules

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
- Theory module quotas follow the source heading tree. New batches retain unfinished work and exclude its questions; synchronization never edits plans or submitted answers.
- Heatmap intensity counts distinct submitted main tasks per Shanghai date; viewing pages and model-only turns do not count. Day details group the day's latest task answers by code self-assessment or adopted theory assessment, including pending and unknown, and link to protected answer/dialogue views.
- Use Agnes as the only model service for all modules. Preserve independent editable prompts and existing request snapshots.
- Repair work is not complete until its regression checks pass; keep README and status reports factual.
- Model evaluation, interview follow-up, interview feedback, daily reflection, source boundary analysis, and topic selection have separate editable prompts and model selections. Keep the Agnes credential in ignored local configuration, never SQLite or exports.
- If a verified reference explicitly says its information cannot determine the answer, do not adopt an automatic scoring verdict without a version-bound human correction. This conservative guard may require manual evaluation for a reference that discusses uncertainty as part of a valid answer; model output alone cannot establish reference sufficiency.
- Settings shows task-specific default prompts as role, input, steps and boundaries, with the fixed output contract readable separately. Do not replace a user's saved prompt automatically; only an explicit edit and save affects new requests. Existing frozen model requests retain their earlier prompt snapshot.
- The credential name is exactly AGNES_API_KEY; do not introduce a shared ambiguous API_KEY alias.
- Default to `agnes-3.0-flash` on the existing Chat Completions endpoint. Honor
  explicit `AGNES_MODEL` values, saved module models and frozen requests.
- Support Agnes through Chat Completions. Never silently fall back to a different model service.
- Persist the exact prompt and model configuration used for a model job so later edits do not rewrite its audit history.
- Re-evaluation creates a new job for the same saved attempt with the current settings; retries retain their snapshot. Preserve human adoption and never duplicate learning completion.
- Persist the Agnes cooldown after HTTP 429 across modules in the same database. Honor Retry-After and require explicit retry after the wait.

## Fixed business rules

- Pending source candidates show the true total and cursor pagination; resolving earlier items must not hide later ones. Model-assisted selection partitions the entire eligible pool by serialized input and output budgets, freezes every partition and setting before calls, and only returns the union after all partitions succeed. Same-key retries keep the original pool and reject changed criteria. Before allocation, compare matched source versions with the frozen selection; reject source changes rather than applying old matches to new versions.
- Never silently drop long variant sources or truncate source-analysis references. Keep full text when it fits, group analysis by actual JSON budget, and explicitly report a single oversized input without calling a model. Variant input and empty results remain stable across retries. Resource ceilings are centralized; this repair does not change the agreed review criteria or per-request token limits. Processing the full pool can require additional calls; show partition progress. Statistics labels must state their time window.

- New Free Practice batches require explicit confirmation and a durable confirmation record. Reads restore the accepted batch across days without drawing new tasks. Legacy/unconfirmed requests do not become confirmed implicitly; the draw/generate button is sufficient confirmation.
- A failed free-practice batch retains explicitly typed model-job, input-budget and idempotency messages, but an unexpected worker exception, including an untyped ValueError, must not expose its raw text in the batch status returned to the browser. Keep full diagnostics in the local service log and offer recovery with the frozen batch.


- Audit repair acceptance: every accepted free request key, including a request deduplicated to another running batch, must recover its original batch. Late browser responses may clear only their own request key. Manual assessment retries preserve their original result and must not replace a newer adoption. Older code attempts cannot silently replace a newer active review basis. Interview drafts must remain separate even when a tab inherits sessionStorage. Review previews use stable session/turn identity and bounded frozen context. Code references include embedded Sheets or report an explicit parsing gap. Day-detail scopes match the task origins used by the heatmap. Provide export and isolated verification actions in the existing settings page.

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
- Backup status compares selected learning record counts with the latest
  local archive and checks for attempts submitted after it was written. Matching counts are not proof of identical contents.
  Explicit verification records the checked archive identity and date locally.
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
- Reading a daily reflection is not answer exposure. Explicit answer/reference/history views and the automatic personal-note reveal in search apply the 24-hour rule. Compare timestamps as absolute instants; the review page hint and valid-pass decision must use the same elapsed 24-hour window, including across daylight-saving changes.
- Review entry reuses same-basis pending tasks across dates, including daily/free work. A conflicting frozen basis needs explicit choice. Preserve original receipts, started work and drafts; never silently replace or duplicate a task.
- Interview follow-ups can be previewed, edited, explicitly confirmed into review, and traced to their session and turn. Model-derived references remain visibly unverified.
- Acceptance includes ten simulated Shanghai learning days in isolated storage, source changes/failures, reflections, review, restored backup, and browser retry/draft checks. Never claim fixture model responses validate real model quality.
- Daily and free activity heatmaps keep their separate scopes. There is no standalone History module; per-question records remain accessible from Review, including ended and superseded review rounds.
- Review lists page active and historical code/theory rounds independently in bounded groups, retain total counts and mastery filtering, and keep historical sections open after paging. Listing and navigation alone do not expose answers.
- Within each mastery group, active review rounds keep their existing oldest-first order; ended rounds show the most recently ended first, using the start time only for legacy rows without an end time.

- Continuous synchronization is core functionality, not a one-time import.
- Task completion, adopted assessment, and review membership are separate states.
- A code answer of "cannot solve" completes the task and automatically enters review.
- The first saved actual answer enrolls a question for consolidation under the current policy; initial learning grants no retroactive review credit. Explicit review admission remains available without creating an answer or pass.
- Free practice accepts a topic description or uniformly samples eligible never-submitted originals; pending tasks are excluded. Models identify a candidate pool, then code randomly samples and persists tasks.
- Local original-question filtering matches the requested text against the current prompt, reference and category uniformly. Do not add topic-specific synonym lists; description-based matching belongs to the existing model selection path.
- Free practice may explicitly generate variants from eligible original text. Store variants as derived questions with frozen source-version and model-job provenance; never add them to the Feishu original pool. Keep references hidden until requested. Generation failures must not create partial tasks. Daily and free activity are counted separately, and free tasks never increase daily targets.
- Confirmed daily/free work persists across new batches and day rollover. Only explicit abandonment cancels the observed unfinished tasks; synchronization cannot redraw, clear completion or change frozen versions.
- Preserve question identity and learning history across content changes. Important changes require a new review basis; old passes cannot silently validate it.
- Source removal never deletes learning facts. Network, permission, pagination, parsing, or identity ambiguity never proves deletion.
- New review policy uses pinned FSRS and requires three consecutive distinct-day independent successes, a final actual learning gap of at least seven days and a next interval of at least thirty days to enter maintenance. A later failure returns to consolidation without erasing historical facts.
- One interview main question is one task. Follow-ups do not increase the target. Derived questions are isolated from Feishu deletion logic.
- Save an answer before model evaluation. Model failure leaves it pending and must not duplicate completion or valid passes.
- User and model reflections are separate. Model claims must cite actual records and must not invent unseen code defects.
- Keep the homepage focused on the heatmap and separate code/theory practice. Personal/model reflections live on their own page and cite actual question/session evidence without revealing hidden answers.
- Interview entry accepts a direction or model-suggested directions, with optional job focus. Also offer one-click review deep dives and classic questions without requiring a large question-bank selector.
- Homepage progress reflects saved daily targets; free practice has separate code/theory batches and statistics. Restore confirmed unfinished work across dates. Changed next-batch inputs never redraw or retire work by navigation.
- Theory H1/H2 headings are modules. H3 is normally a question; an explicit-question H3 remains the question when its answer starts with H4-H6. Only a non-question H3 may become a container. H4-H6 are interpreted from context, so a question-like deeper heading after an empty container may be a question while a deeper heading inside an H3 answer remains reference structure. Ordinary paragraphs are reference content. Exclude incompatible legacy non-heading questions from future allocation without deleting tasks, versions, or answers.
- Code questions require a current H3 anchor. If a confirmed code anchor changes to another heading level, retain its history but exclude it from allocation until the source again contains a valid H3 question.
- Alignment accepts an optional user change description, retains it in the run report, and supplies it to model review. The description never proves deletion or replaces complete source discovery.
- A native-table attachment is part of the owning version's material closure. A pending, failed, or missing nested attachment keeps the version incomplete, blocks allocation, and renders an explicit gap instead of an empty cell.
- Local theory reparse may reuse historical archived materials only for the same source, block kind/token, and current frozen dependency digest (or the identical snapshot when no digest was recorded). Verify every file hash and nested table/sheet structure before reporting complete; insufficient evidence remains pending and requires explicit remote alignment.
- Default screens show learning outcomes, not API JSON, internal IDs, or service configuration. Keep independent editable prompts in collapsed sections with purpose and output-budget rationale. Rollover refreshes clean pages on local-day change; dirty forms must retain text.
