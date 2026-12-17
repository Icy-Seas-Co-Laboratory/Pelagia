# SkerryKV Storage

Pelagia uses two logical SkerryKV roles. Cold storage contains source,
preprocessed, and background frame payloads. Hot storage contains candidate and
refined ROI images and masks. Configure `[cold_storage]` and `[hot_storage]`
independently; both normally use `http://127.0.0.1:7788` in development.

Tokens belong in environment variables, not checked-in TOML files:

```bash
export PELAGIA_COLD_STORAGE_TOKEN="$SKERRY_TOKEN"
export PELAGIA_HOT_STORAGE_TOKEN="$SKERRY_TOKEN"
```

`scripts/pelagia_dev_stack.sh` starts a shared loopback SkerryKV service by
default. It creates data in `data/skerry-cold`; point hot storage at a different
endpoint and set `SKERRY_HOT_ROOT` to start a separate local instance. The TOML
worker stack reads the same endpoint and token fields and starts its shared
instance from `[skerry]`; set `managed = true` for externally operated stores.

## Status and storage metrics

Open **Status → Health** in Pelagia. The SkerryKV section probes each distinct
configured endpoint. Server admins can see reported disk use (segment file sizes
plus the index), live payload size, and cache memory, budgets, entries, hits,
misses, and evictions where reported. The total counts a shared endpoint once
and is incomplete when a store cannot report both sizes. This measures the
store’s reported file sizes. Filesystem capacity, free space, and other files
on the volume are outside those figures.

Cache hits, misses, and evictions are cumulative for the running SkerryKV
process. The hit rate is hits divided by hits plus misses. The API uses the
configured storage credentials and reports when SkerryKV denies access to its
status endpoint. Older versions may omit some fields. Pelagia identifies stale
disk figures when SkerryKV reports them.

Buffered object reads retry transient timeouts and HTTP 429, 502, 503, or 504
twice before returning the failure to the calling job. Missing objects surface
immediately. For a workload with frequent timeouts, inspect live request latency,
checkpoint progress, and free space on the SkerryKV volume together.

Retained ROI verification, Oracle evidence dispatch, ROI training exports, and
retained refinement payload audits use bounded batch reads for objects with
recorded byte counts. Older endpoints and objects without a known size use
individual reads. Exports and audits still compute the SHA-256 digests required
by their formats, and audits report missing objects and size conflicts per key.

SkerryKV objects are immutable and content addressed. PostgreSQL is the source
of project ownership and object references, so do not use a hash obtained from
another project to bypass Pelagia authorization. SkerryKV supports object deletion
and physical garbage collection with an administrator token. Pelagia does not yet
automatically delete objects: its reference checks and concurrent writers must be
coordinated across all projects and storage roles before deletion can be safe.
Plan capacity for unreferenced objects and back up each store alongside PostgreSQL.

For a maintenance-window backup, stop Pelagia, snapshot PostgreSQL and each
SkerryKV root, then run `skerry verify --path <copied-root>` before accepting
the copy. Restore both the database and matching object-store snapshots before
restarting Pelagia.
