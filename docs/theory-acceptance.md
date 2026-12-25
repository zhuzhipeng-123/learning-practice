# Theory Acceptance

## Theory question design and acceptance

The active Agnes guide is docs/theory-question-design.md. A good question
supplies necessary context, asks one main thinking
task and leaves retrieval/explanation to the learner. Keep clear questions intact;
clarify or split only where useful. A split stays inside the original task: the
list, daily target and completion/review facts count the parent once. Preserve
child answers and coverage; partial coverage is not mastery of the whole parent.
AI explanations are hidden companion material, never replacements for source
references or automatic grading evidence. Freeze the guide and generated wording
with each new request.
The source-mapped implementation and test plan is
docs/theory-question-implementation-plan.md; the staged execution prompt and
progress ledger are in docs/theory-question-handoff.md. P0-P8 there belong only
to this feature. The four-question version is live on the official local service
as of November 14, after backup, restored-copy rehearsal and verified migration.
It stores progress in schema 33 and checks part revisions against the archived
SQLite snapshot. Confirmed daily and free original theory allocations freeze
requests with the allocation, then enqueue them after commit. Up to four
questions run concurrently. Real Agnes calls for theory design have two in-flight
slots and staggered starts. A 429 shares the provider cooldown and may resume
the same call once within the original three-minute budget. When an unstarted theory question is still organizing,
the Today page prefers available practice and displays the background status.
A keep decision uses the original form even if the output includes unused notes.
Invalid candidate fields and unknown reference IDs can use the existing bounded
revision. The revised wording still has to pass independent review. In the
review response only, `key` may stand for `part_key`, and boolean clarification
safety maps to pass or fail. Review the learner-visible question and shared context
for answer leaks. While answering, show a fixed partial-coverage notice and keep
the model's scope note in the frozen record. An initial insufficient result gets
one reconsideration from the frozen source within the existing revision budget.
An original question with an explicit parenthetical answer displays its stem first
and preserves the complete original under an expand control. When a keep response
would expose a recognized parenthetical answer and the reference is short, the
application submits the safe stem and source to the independent reviewer.
A partial practice question is valid when the frozen source supports at least one
concrete learning objective. Clarify an original question that supplies its answer.
Embedded reference Sheets can be used when their complete archived text is
already included in the frozen reference text. Each question has one three-minute budget across
queuing, generation, review, and repair. The original stays playable at expiry,
and late output cannot publish. Keep the bounded queue and independent review
per changed candidate. New requests require literal frozen-source excerpts for each
answer and a separate condition-preservation check. New wording requests
keep the answer excerpts and question conditions as separate fields. The
application assembles the actual question from these conditions and has it
reviewed with exactly the source excerpts that will be shown as guidance.
An answer excerpt must appear in the frozen reference. Short references offer
numbered original excerpts to reduce copying errors, while other references
still support verbatim quotations. Conditions may also cite
the frozen original question and chapter. A unique source sentence may restore
a near-exact excerpt with stray text at an edge. Conditions cannot contradict
the actual question. The question cannot assert an exhaustive classification
that the frozen source does not state. A causal question needs causal evidence. A clearly missing graphical reading cannot be reported as a vetted
keep decision. The raw draft and
older published wording remain frozen. Identical single-question rewrites with
no added conditions are keep decisions. An invalid review format may be retried
once within the existing deadline without regenerating the question. The review
binds the validated excerpts by question-local index. New requests use the
role-specific section of the frozen design guide and freeze the exact model
input alongside internal job data. Generation receives the original and its
source. Review receives the displayed questions, local answer excerpts,
optional clarification, and the source for coverage. Internal identifiers,
raw drafts, old schema fields, and the other role's guidance stay out of
the model input. Versioned prompts include only the active response contract. Each part must contain one answering task.
It receives the optional hints for independent checking. A new scoped hint is saved only after it passes.
Opening the folded original wording is a neutral view and does not mark the answer as unable or change its review result.
It receives separate views
of the learner question and the answer excerpts. Conflicting positive checks
with invalid excerpt indices or a private-answer leak claim can receive one
review-only retry. Structured requests may omit unused legacy
draft fields. Keep and insufficient replies use only their decision fields, and
unused extra model fields stay in the raw reply. A standalone condition string
is accepted only as a source anchor. An idempotent retry question that varies
request contents must preserve the shared key and user when its excerpts
require those conditions. An excerpt that only states two concepts differ cannot answer a
comparison. Asking for a method name requires a name in the source when the
question has already described the method. An independently reviewed subset may be adopted after a split
loses a mechanically rejected part, with partial coverage. Original excerpt IDs may be returned as integers or
the exact numbered keys. Known local passage keys are accepted if returned
in the legacy citation field. Program-capped partial coverage fills a missing
scope note. Explicit source exclusions cap coverage for open-ended lists.
Numeric answer references are normalized before checking. If the initial or revised draft has a question-fit
problem and normal repair fails, try one narrow verified question within the
same deadline. Short titles that lack an
answering task can produce partial practice only, even if both models claim full. Short title fragments without an answering task cannot be
kept by the model. A problem confined to optional clarification is a help-safety
finding. Split only when useful, with two to eight parts per
parent question. A keep decision uses the original form without generating
or publishing guidance. Status reads are inert and undelivered jobs remain
explicitly recoverable. Startup retains interrupted work for explicit retry. Once answering starts,
keep the selected wording fixed. Guided drafts use revision checks. The guided
final submission stores its snapshot, completes the parent through the existing
submission service, and writes both receipts in one transaction. New guided
evaluations freeze the actual questions and per-part answers beside the original
reference. Guided review facts require whole coverage for independent success.
Partial results retain learning time without changing the review card's grade.
Explicit help records parent exposure before returning answer-bearing material.
The guided page keeps each tab's working answers and frozen requests in session
storage. Server writes compare revisions. A conflict preserves local edits and
requires explicit review of the latest progress before saving again. The page
keeps the original question and restores the review filter and page after a
confirmed submission. Tabbit Chromium verified the 12 browser scenarios with
local model substitutes. The final full suite and a source-independent wheel
installation verified the packaged templates, scripts and exact guide in both
model requests. The schema 33 restore tests also cover continued draft saving
without assessment. Practice shows prior notes separately and reveals theory
answers alongside the matching frozen reference. Code practice shows notes
and self-assessment. Keep direct source links and standalone review enrollment
out of practice. Real model speed and wording quality remain unmeasured.
