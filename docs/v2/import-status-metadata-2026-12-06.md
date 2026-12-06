# Imports, job notices and asset metadata

Raw-source imports use the versioned `sha256-prefix16m-v1` source identity to
detect matching operational inputs within the current project. It combines source
file size with a SHA-256 digest of at most its first 16 MiB; sequences fold every
member's path and size while allocating that same 16 MiB content-read budget in
deterministic relative-path order. This bounded identity
is not a whole-file integrity checksum, so a false match is an accepted tradeoff
for observational source registration. Legacy `sha256:<digest>` records retain
their full-checksum meaning. A new bounded registration can recognize a legacy
record only when that record's current project-local source path remains readable
and has the same bounded identity; a missing legacy source is not guessed and
does not trigger an unbounded full-hash fallback. Preview identifies matching registered identities
and repeated identities within the selected batch. Registration repeats the
check under a project/identity transaction lock, so simultaneous imports cannot
both register the same input identity. Duplicates are skipped, with a dismissible
warning and a registered/skipped summary. Content is not deduplicated across
project boundaries and no visual or approximate matching is performed. Existing
duplicate records are retained. Migration 0073 adds a nonunique
project/checksum lookup index.

Job failure notices belong to their job rows and inspection history. Closing a
notice acknowledges that failure on the current browser for that user/project;
it does not change the job, erase its history or hide unresolved failure counts.
A later failure can produce a fresh notice. A previously claimed job yielding
normally is not classified as a retry without actual failure information.

Status → Assets supports individual and selected-asset collection and descriptive
metadata edits. Comma/Enter/blur collection entry adds chips; removing a chip
removes that membership from the chosen assets. Bulk changes preserve fields that
were not explicitly changed. Exact batches are limited to 250 assets, validated
and committed atomically within one project. Viewer accounts cannot edit assets.
Acquisition facts, source identities and processing products are read-only here;
use the existing registration-context correction workflow to change acquisition
facts. Finalized projects must use **Revert to Processing** before raw asset
metadata changes, following the existing project asset guard.

Shift-click selects the inclusive range in displayed order; Space and double
click toggle selection. A hidden anchor starts a new range at the clicked item.
Selection outside a range is retained, and changing renderer preserves selection.
Focus and selection remain separate. Collection browsing and the processing-step
table now use the same conventions. Embedded editing controls keep their own
keyboard actions.

List views use the shared column gear and persist column visibility/order.
Status Assets offers acquisition/storage/source and descriptive metadata columns.
Import Assets additionally exposes its existing media fields such as frame count,
dimensions, timing, scan type, polarity and SHA-256. Collection lists and processing
steps also expose column configuration. Only supported server-backed sort keys
are interactive; descriptive metadata columns do not pretend to offer global sort.

Changed metadata produces transaction-coupled audit events with actor/context and
bounded old/new values. No-ops leave timestamps/history untouched. Source frame
counts come from recorded source facts; the Status list does not count stored
frame rows per asset. Unknown totals are displayed as unknown.

Acceptance on December 6, 2026: 50 focused backend checks and the combined isolated
browser scenarios passed, including duplicate registration races, warning reset,
job acknowledgement, permissions/lifecycle, bulk metadata, all displayed-order
ranges under test, configurable columns and source/collection image rendering.
Desktop light/dark and 390px layouts were inspected. Migration 0073 was applied
and the API refreshed while the processing workers continued running.
