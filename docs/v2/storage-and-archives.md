# Retained payload verification and project archives

Project managers can run **Verify stored payloads** on a completed generation
in Review. `POST /v2/generations/{id}/verify-payloads` reads each distinct hot
object referenced by the generation's frozen inputs and published observations.
The report identifies absent objects and discrepancies between recorded and
observed byte lengths. SHA-256 values are observations of the fetched bytes.
Store addresses can use a deployment-specific digest algorithm.

Production recipes that reuse a complete ROI population rely on the recorded
source binding and retained generation. They do not scan the source file or
prefetch all ROI images and masks to verify storage. Workers still validate
payloads when they read them for processing or inference.

The check accepts up to 1,000 inputs and 1,000 outputs, 4,000 distinct references,
and 128 MiB of declared object bytes. It is scoped to the authenticated project.
The reference inventory covers the retained refinement generation, with other
project data handled by future archive work.

**Administration → Projects** reports project-scoped, recorded source and
ROI/mask byte counts, plus filesystem capacity for default imports and
artifacts. SkerryKV disk metrics describe shared services. Recorded sizes can
include multiple references to the same stored bytes and cannot predict
reclaimable disk space. Project-scoped PostgreSQL references identify which
objects a project uses. In the default deployment, the hot and cold SkerryKV
services address objects by content hash across projects.
Deployments can switch to [dedicated project payload stores](../project-storage.md).
After cutover, the inspector can report the actual segment and index disk use
for the selected project.

Deactivation prevents project sessions and new worker claims. It allows
already leased work to finish and keeps queued jobs for reactivation. A
deactivated project is still online storage and has not passed an archive
quiescence check.

A native project snapshot contains compressed PostgreSQL metadata, a local
UUID catalog, and retained payloads. The archive fence ties the export to a
drained project revision. Local detachment requires a successful isolated
restore and an available registered copy. See the [operator rollout and
commands](postgres-schema-improvement-plan.md#archive-and-detach).

## Project lifecycle and UUID search

**Administration → Projects** provides **Deactivate**, **Reactivate**,
registered archive locations, and **Preview archive scope**. The preview
counts known PostgreSQL rows, distinct stored payload references, and declared
external file dependencies. It also flags tables whose ownership needs review.
`pelagia preview-project-archive PROJECT_UUID` returns the detailed inventory.
A deactivated project can be reactivated from its local data. Detachment
requires a verified archive and a registered UUID catalog, followed by
explicit removal of the local detailed records and payloads. Restore verifies
the archive and reconstructs the original identities before activation.
Show the project's current state, the location and verification status of its
archive copies, and the action available in that state.

**Find by UUID** in the account menu searches across projects the
signed-in user can access, including projects outside the current workspace.
The existing `GET /v2/resolve/{record_id}` resolves live records in the selected
project. `GET /v2/search/uuid/{record_id}` checks indexed PostgreSQL identities
and registered archive catalogs in a rebuildable local SQLite index.
Archived results include the UUID, entity type, project, archive identifier,
export timestamp, and artifact name or approved locator. Include archive
availability when known and distinguish an offline archive from a missing
record. Multiple matching entities or archive copies can be represented
explicitly. A restored record should link to the live workspace and retain its
archive history.

Each archive should carry a versioned `catalog.sqlite` and publish a verified
copy alongside its manifest. This allows discovery while the archive volume is
offline, including when the transport artifact is a `.tar.gz`. The server-local
SQLite lookup index can be rebuilt from the verified catalogs. Index the binary
UUID, entity type, and archive ID. Store the filename, destination, checksum,
and export date once per artifact in the production archive registry.
PostgreSQL remains authoritative for project state, archive registrations,
access permissions, and lifecycle audit. SQLite supports the exact lookups.
Compressed Parquet is a candidate for bulk metadata inside the archive.

### Register an archive location

Use `[artifacts].project_archive_root` for the approved archive volume. It
defaults to `project-archives` under `[artifacts].local_root`. Keep
`[artifacts].local_root` on server-local storage so search can open its
SQLite index while the archive volume is offline.

Pelagia can export an inactive project to a directory snapshot and register
its UUID catalog when file verification passes.

```sh
pelagia export-project-snapshot PROJECT_UUID
```

Keep the project inactive while the snapshot runs and let claimed jobs finish
before exporting. Pelagia writes the snapshot directly beneath the configured
archive root. The snapshot includes compressed project database tables, the
UUID catalog, and available stored payloads. The manifest lists external
dependencies and coverage limits. If the snapshot was published and
registration needs a retry, run `pelagia register-project-snapshot SNAPSHOT_DIRECTORY`.
An abrupt process termination can leave a hidden staging directory named
`.ARCHIVE_UUID.*` beneath the archive root. After confirming the export process
has stopped, remove that staging directory to reclaim its space. A published
snapshot uses the archive UUID without the leading dot or staging suffix.

### Register an existing archive file

An archive producer supplies UTF-8 JSON Lines containing one
`{"id":"<record UUID>","kind":"observation"}` object per archived record.
Use the existing archive's inventory so the sidecar describes records present
in that copy. Generate the sidecar beside the artifact.

```sh
pelagia write-archive-catalog ARCHIVE_UUID records.jsonl catalog.sqlite
```

Save a location manifest beside the artifact and sidecar. Use the same archive
UUID and the original export timestamp when registering a second copy.

```json
{
  "format": "pelagia.archive-location.v1",
  "archive_id": "dc25c83c-98e0-4e3a-803b-c61b9f14c743",
  "project_id": "fc64f6f3-204d-4b0c-83d2-9800d5c62771",
  "exported_at": "2026-12-15T17:30:00Z",
  "artifact": "project.tar.gz",
  "artifact_sha256": "<SHA-256 of project.tar.gz>",
  "catalog": "catalog.sqlite",
  "catalog_sha256": "<SHA-256 from write-archive-catalog>"
}
```

```sh
pelagia register-project-archive /mnt/pelagia-archives/project/location.json
pelagia check-project-archive ARCHIVE_UUID
pelagia rebuild-archive-search
```

Registration checks both file digests and the catalog's archive identity.
Search shows the last recorded availability, so an interactive lookup
can succeed without contacting the archive volume. Rebuilding reads the
verified sidecars retained on the server. Registration verifies file integrity
and discovery. A native archive restore must independently establish
scientific completeness before a project becomes eligible for detachment.

Publish and verify the archive, register its catalog, then verify search
coverage before detaching local records. Search must enforce current project
permissions before disclosing a match or its location. Coverage checks include
lookup while the archive is offline, rebuild of the local index, lookup across
projects, revoked access, multiple archive copies, and continuity from
detachment through restore. If the archive index is unavailable or incomplete,
surface that condition for authorized searches.

## Proposed compact detached archives

A compact archive preserves scientific records and omits selected intermediate
payload bytes after demonstrating that they can be recreated. Start with the
**preprocessed frame** produced by flat-field correction. A normal archive
retains all payloads. Compaction is an explicit archive option whose dry run
reports eligible products, unique bytes that could be omitted, and estimated
restore work. For an existing detached archive, publish a separately verified
archive revision before retiring the previous copy.

For each omitted frame, the manifest must preserve the product and checkpoint
identities, lineage, and the original encoded payload descriptor and SHA-256.
Its reconstruction recipe must identify the exact input arrays, frozen preset
revision and effective settings, correction axis and profile, processing
implementation, and output codec and settings. If the profile was calculated
from a support window, retain the profile or the verified inputs and provenance
needed to recompute it. For presets that consumed decoded raw imagery before
lossy storage, retain a lossless copy of those inputs or the original source and
the decoder needed to reproduce them. A stored JPEG can differ from the array
the original correction used.

Before omitting an object, replay its recipe using the proposed archive's
retained inputs and verify the output against the original encoded checksum and
descriptor. Keep the bytes when replay is unavailable or differs, when any
dependency cannot be verified, or when a retained reference still needs them.
Count savings by unique payload, including when several products share a hash.
The first policy retains original imagery, published ROI imagery and masks,
measurements, evidence, annotations, and released artifacts.

Restore must rebuild and verify omitted frames before marking their payloads
available. A failed reconstruction identifies the affected product and leaves
the restore unverified. Acceptance requires an isolated round trip that checks
the restored bytes, product IDs and downstream references, including fixtures
for a stored profile, a support-window profile, a lossy source copy,
nonmatching replay, and a payload also used by a retained product.

## Permanently delete project records

Deactivate the project and drain its worker leases and submission claims.
A system administrator can permanently remove its PostgreSQL records without
an archive by confirming the project key and recording a reason.

```bash
pelagia purge-project PROJECT_UUID --confirm-project-key PROJECT_KEY --reason "Approved permanent deletion" --online
pelagia project-removal-status PROJECT_UUID
```

Use detachment for projects with a registered archive. Permanent deletion
removes the project identity, scientific and operational rows, memberships,
and project sessions. A durable ledger records table and batch progress.
After an interruption, rerun the same command to resume. Foreign-key effects
outside the chosen project roll back the current batch.

For a dedicated SkerryKV namespace, the ledger records the verified endpoint
and marker. Physical retirement requires the deployment's store-to-volume
mapping. Shared namespaces queue known hashes for reference-checked removal.
SkerryKV garbage collection can reclaim objects after Pelagia issues the
corresponding deletes. PostgreSQL can reuse freed row space after vacuuming.
Use filesystem metrics to measure how much disk space was actually returned.
