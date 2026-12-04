# Frozen observation selections

The first shared scientific selection resource stores immutable observation
membership in PostgreSQL. It extends the existing Review scope and versioned
products rather than introducing another Registry store or query language.

An all-matching selection materializes its rows with one `INSERT … SELECT` so
mutable labels and preferred-generation pointers are evaluated in one database
snapshot. Explicit selections resolve project-authorized IDs independently of
the current browsing filters. Stable member positions support bounded reads.
The selection records its capture boundary, canonical request digest, requested
exclusions, owner, project and exact count. Idempotent request IDs recover the
same selection after a lost response; changed intent conflicts.

Membership binds each exact observation to its generation and captured human
assertion revision. Annotation snapshots preserve names, notes, actor and parent
revision even when the vocabulary or current assertion changes. Composite
foreign keys prevent cross-project membership and mismatched generations.
Selection ownership is checked after current project authorization on every
read and product request. The existing auth-disabled development principal has
no user row; a NULL owner represents that project's shared development owner,
with NULL-safe uniqueness and lookup. Real sessions never use this owner.

Review keeps focus, the working explicit selection, and saved frozen populations
visibly distinct. Saved populations show exact counts and paged member previews;
they do not populate a browser set with every UUID. Inspection shows current
annotations, while selection exports retain captured assertions. Export links
use the durable selection ID and survive refresh.

Geometry products consume this resource across generations with server cursors
and spooled files, preserving immutable record/run/configuration references.
Multiple generations are not assumed to be independent biological organisms.
The original bounded generation products remain available for compatibility.

This is an observation foundation. Saved live queries, collection/profile
selectors, asset baskets, bulk annotation execution, dataset revisions and
portable SQLite workflows remain separate milestones. Freezing and ZIP
preparation still occupy a request; durable asynchronous jobs, quotas,
unreferenced-selection lifecycle, disconnect/restart recovery and realistic
scale measurements remain required before production-scale claims.

Migration `0046` is additive. Existing records and IDs remain unchanged. Apply
it through the normal schema initialization/upgrade path. Application rollback
can leave the new tables intact. Do not drop referenced scientific selections
or downgrade the database by deleting their records.
