# Manage projects, workers, and Oracle Builder

## Project availability and storage

**Administration** opens on **Projects**. Select a project to inspect its
storage estimate and queue activity. The estimate includes the sizes recorded
for source registrations and ROI and mask payloads. Identical content can share
an object across records or projects. The estimate excludes unmeasured data,
including stored frame objects, database overhead, and other artifacts.

System administrators can deactivate or reactivate projects. Deactivation
suspends access through project sessions and new job leases. Already leased
work can finish. Queued work becomes eligible again on activation. If you
deactivate the project open in your workbench, Administration stays open in a
server session without a selected project.

**Server disk space** shows filesystem capacity for the configured default
import and artifact paths. They can share a volume. It also shows shared
SkerryKV disk use when the service reports it. Those metrics measure different
parts of the deployment and should not be added together.

Deactivation retains the project and its files. **Preview archive scope**
shows the database records, payload references, and external dependencies
associated with the project. Registered archive copies show their export time,
location, and last checked availability.

Use **Find by UUID** in the account menu to find records in any project you
can access, including archived records whose archive volume is offline. An
operator can export an inactive project snapshot or register an existing
archive file with its catalog. See the
[project lifecycle and UUID search guide](../storage-and-archives.md#project-lifecycle-and-uuid-search).

## Start and stop workers

Open **Administration → Workers** as a system administrator.
Choose a CPU or ML profile, then select **Start worker**. CPU workers process
the registered non-ML stages. ML workers dispatch evidence to Oracle Builder;
TensorFlow and the GPU remain in that separate service.

**Graceful stop** stops further job claims and lets current work finish before
the worker exits. A busy worker shows **Draining**. Its committed products and
remaining queue work are preserved. The GUI does not forcibly kill a process.
Existing externally launched workers can also receive a cooperative stop; a
remote worker must still be responsive to observe it.

Starts are host-local and use server-defined profiles. The API accepts no shell
commands, executable paths or environment overrides. Duplicate request IDs
replay the original start. A server-wide worker limit and separate ML limit
prevent accidental process proliferation; the default ML limit is one.

Administrators must explicitly enable local process starts in server config:

```toml
[administration]
worker_control_enabled = true
state_directory = "./.pelagia/administration"
worker_limit = 16
ml_worker_limit = 1
```

The equivalent enable flag is `PELAGIA_ADMIN_WORKER_CONTROL_ENABLED=1`.
The state directory must be writable by the server account. A restarted API
adopts its still-running managed workers rather than starting replacements.
Workers launched through another service manager retain that manager's startup
policy; use its controls if it automatically restarts a stopped process.

## Configure Oracle Builder

Open **Administration → Settings → Oracle Builder** as a system administrator.
Enter the HTTP(S) service URL, enable or disable inference, and optionally set an
API token. Tokens are write-only: reopening the dialog shows whether a token is
configured without returning it. An empty token field preserves the existing
credential; **Clear saved token** explicitly removes it.

**Test connection** probes readiness using the draft values without saving or
loading a model. **Save** applies the connection to new requests and work units
on this server host. In-flight inference retains its configuration snapshot.
Queued work retains its pinned model artifact and fingerprint; changing the URL
does not authorize a different model under the same identity.

Request item and payload limits must fit the Oracle service configuration.
The Pelagia protocol supports up to 1,024 items per request. These transport
limits are separate from model memory, worker memory or checkpoint discovery.

## Persistence and deployment scope

Operational settings and redacted audit records are stored under the private
administration directory, separately from scientific data. Directory/file
permissions restrict stored credentials to the service account. Back up that
directory securely; never add it to a source repository.

API processes and managed workers on the same host and database connection
identity/schema share these settings. Use consistent database host names and
state-directory configuration; GUI-managed workers inherit these automatically.
This is a host-local control plane, not a distributed worker launcher.
Provision Oracle settings separately on other worker hosts. Out-of-band rollback
of operational settings requires restarting processes to clear cached revisions.

If Oracle becomes unavailable, see [Recover Oracle Builder work](oracle-recovery.md).
