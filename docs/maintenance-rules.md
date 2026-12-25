# Maintenance Rules

## Behavior-preserving maintenance

Template/CSS readability edits preserve text-bearing element contents, Jinja
expressions, DOM attributes, CSS declarations and cascade order. Compare frozen
rendered output and browser layout before/after at desktop and narrow widths.

The current incremental cleanup is tracked in docs/simplification-progress.md.
Move shared test builders into the existing purpose-specific fixture modules;
their implementation, test assertions and production behavior must stay intact.
Each helper family is a separate verified batch before proceeding to the next.
Use tests/source_fixtures.py for pure source block/draft builders,
tests/learning_fixtures.py for learning facts, tests/practice_fixtures.py for
practice scenarios, tests/sync_fixtures.py for source sync scenarios, and
tests/service_fixtures.py for external-service doubles. Common database/plugin
helpers and request headers live in tests/helpers.py. Fixture modules and tests
must not import test modules as helper libraries; move dependencies first.

Reduce code in small verified batches. Remove retired helpers only after checking
imports, dynamic plugin entrypoints, public capabilities, routes, scripts and tests.
Consolidate actual repetition while preserving request models, server-owned identity
and timestamps, immutable receipts and existing workflows. Use an isolated code
copy while the official service is live. Keep private files and historical data.
Measure source changes and validate behavior; do not add abstractions just to change
file counts. Publication and formal service restarts need explicit authorization.
Submission routes share the server-owned Submission constructor; validated client
fields must not override task identity, request identity or server timestamps.
When reusing request-header aliases, keep mandatory and optional headers distinct.
Resident HTTP endpoints are grouped by practice, task management, knowledge
editing and frozen materials; app/routes/api.py only assembles those routers.
Keep request models with their owning endpoints and preserve HTTP contracts.
Use tests/helpers.py's bind_test_runtime for test plugin registration. Keep
connection setup and teardown in the owning fixtures. The repair_module_reply
function in app/core/model_execution.py saves the owned repair snapshot and sends
one repair request after committing it. Interview preparation, interview feedback
and daily reflection keep their own validation and repair instructions.
Practice-page queries/context live in app/routes/practice_context.py; preserve
query order, frozen version selection, conditional reads and template keys.
Free-practice callers share selection/allocation steps in free_requests.py. Keep
direct/batch type validation, plan timing, errors, owner checks and outputs distinct.
HTTP utilities own requests/storage/drafts; practice_queue.js owns delegated task
cancellation and abandonment/recovery. Preserve script order and bubbling events.
Static module metadata and fixed protocols live in core/model_definitions.py;
llm_config re-exports existing names and owns credentials/settings/request freezing.
Prompt strings, concatenation order, newlines and frozen hashes are compatibility.
Shared HTTP dependency aliases live in app/routes/dependencies.py. Preserve the
original get_database/get_readonly_database/get_write_database callable identities.
Keep unbounded required, bounded required (1-200 characters) and optional request
keys distinct. Optional aliases still require an explicit None parameter default.

Abandonment sends the observed unfinished task selection on the first click.
Remove abandoned rows from daily and free-practice lists and expose previous
notes only inside practice. Free-practice queue changes invalidate older in-flight
list reads and batch replies. Keep stored task facts and idempotent receipts.
Daily and free-practice footprint calendars show the whole date range in monthly grids
that wrap to fit the viewport. Theory cards report the visible wording and
generation state. When a guided exercise opens, keep the original prompt directly
below its rewritten question. A topic-only label with supporting source text
requires an actionable question. Decide necessity and evidence scope before
drafting a change. Mixed reference text and completed images allow
text-supported wording with partial coverage. Prompt images and incomplete
material still block text-based generation. A count mismatch can use the existing single
revision within the same deadline. Connection establishment failures can retry the same step twice. Review finding fields contain blocking issues
only, and a revision still requires a complete explanation for each question.
