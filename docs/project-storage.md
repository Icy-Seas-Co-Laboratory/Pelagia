# Dedicated project payload stores

Pelagia can route each project's frame, ROI, mask, telemetry, and analysis
payloads to one dedicated SkerryKV endpoint. The PostgreSQL catalog and Pelagia
worker pool remain shared. SkerryKV must run with a different writable store
directory and endpoint for each project. Each endpoint serves both payload
roles for its project. Configure the same project endpoints for the API,
workers, and CLI.

## Prepare the cutover

1. Take a consistent [instance backup](backup.md) and confirm it can be
   restored. Make sure the shared SkerryKV stores are used exclusively by this
   Pelagia deployment before enabling source deletion. Account for any other
   applications, catalogs, or plugins with their own object references.
2. Stop the Pelagia API, workers and direct database or payload writers. Keep
   SkerryKV running. Initialize the updated PostgreSQL schema with
   `pelagia init-system`.
3. Provision one SkerryKV service and datastore directory per project UUID,
   including inactive projects. Use separate service credentials and volumes
   where practical. Configure each endpoint in the Pelagia deployment
   configuration. The migration validates that distinct URLs lead to
   independent object namespaces.
4. Keep the existing `[cold_storage]` and `[hot_storage]` connections pointed
   at the source services during the migration. To reclaim source bytes, their
   SkerryKV stores must support deletion and GC, and the source credentials
   must have native administrator privileges.

For a host-local service, initialize its directory with
`skerry init --path /srv/skerry/PROJECT_UUID`. Set a unique `[server].listen`
in that directory's `config.toml`, then run
`skerry serve --config /srv/skerry/PROJECT_UUID/config.toml` under your service
manager with that instance's `SKERRY_TOKEN`.

The Pelagia configuration identifies the provisioned store by project UUID.

```toml
[project_storage."a1234567-89ab-4cde-8f01-23456789abcd"]
endpoint = "http://127.0.0.1:7791"
token = "<project service credential>"
timeout_seconds = 120
```

Store credentials in private deployment configuration. PostgreSQL records the
endpoint and an identity marker for the namespace. Pelagia rejects a missing
or mismatched binding when it resolves a payload store.

## Move existing payloads in batches

```bash
pelagia migrate-project-storage --offline --release-source \
  --source-root /srv/skerry/shared --batch-objects 256 --batch-mib 64
```

Use one `--source-root` for each local source datastore directory available to
the migration host. This lets Pelagia prioritize objects in the same sealed
segment so SkerryKV can reclaim whole files earlier. Pelagia still verifies
every object through the service. Remote sources can omit these arguments.
Run the command without `--release-source` to retain the original stores and
skip reclamation during the transfer.

Pelagia inventories its built-in project payload references in PostgreSQL.
Each object is streamed directly to every destination project that references
it. Pelagia checks the destination object identity, byte length and SHA-256.
Source deletion follows the durable verification checkpoint for all owners.
SkerryKV runs a GC pass after each batch in release mode. Objects outside the
inventory remain in the shared stores. Registered raw files, local export
artifacts, and PostgreSQL data remain at their existing locations.

The command avoids a full second payload copy before reclamation. A batch
still requires space for its verified destination copies, plus the SkerryKV
index, journal, staging, and GC workspace. A single large object and its
project copies may exceed the batch byte target. Active segments cannot be
reclaimed until sealed, and GC may skip a sealed segment whose live copy
exceeds its configured budget. Per-project copies of previously shared objects
can also increase the final storage requirement. A full source disk can
therefore require destination capacity on another volume.

The command emits progress and checkpoints each verified object. After a
failure or interruption, run the same command against the same source and
destination namespaces, with the same release mode. A SkerryKV disk-reserve
response triggers reclaim of eligible verified batches before the command
retries or stops. Free capacity or relocate a destination datastore to a
larger volume while preserving its namespace and endpoint before resuming.
Keep Pelagia stopped until the command reports completion.
The final transaction enables all project routes together, records the
verified object count, and releases the PostgreSQL space used by the
migration inventory. A PostgreSQL-only
rollback after source release cannot recreate deleted objects. Restore the
consistent instance backup to roll back the cutover.

## Provision later projects

After cutover, create the project record and provision a new SkerryKV service.
Add its UUID and endpoint to the deployment configuration, then run
`pelagia bind-project-storage PROJECT_UUID`. This command only binds projects
with no existing payload references. Restart the API and workers with the
updated configuration. Unbound projects cannot use shared storage or receive
job leases. **Administration → Projects → Storage estimate** shows the
dedicated store's measured payload disk use when available.

Dedicated stores provide a project storage boundary. Export to an archival
share, isolated restore, and removal of the local project still require the
[project archive workflow](v2/storage-and-archives.md).
