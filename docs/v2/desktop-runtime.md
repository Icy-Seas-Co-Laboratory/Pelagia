# Pelagia Server runtime

The Pelagia Server desktop application manages this headless runtime. It is
also usable by an OS service manager, which is the intended owner after the
desktop window has closed. The runtime starts only fixed Pelagia service roles;
it does not accept shell commands, paths, or environment variables from a GUI.
Its file paths are instead explicit, operator-owned values in the installed
runtime configuration.

## Runtime configuration

Store a `version: 1` JSON document outside an application bundle. Every path
is absolute. Keep the Pelagia TOML and PostgreSQL/Skerry credentials protected
by the account that runs the service.

```json
{
  "version": 1,
  "state_directory": "/srv/pelagia/state",
  "pelagia_config": "/srv/pelagia/config.toml",
  "python": "/opt/pelagia-runtime/bin/python",
  "api": {"host": "127.0.0.1", "port": 8000, "enabled": true},
  "workers": [
    {"id": "cpu-1", "profile": "cpu", "stages": ["preprocess_frames", "segment"], "restart_policy": "always"},
    {"id": "ml-1", "profile": "ml", "stages": ["classify"]}
  ],
  "skerry": {"mode": "external"}
}
```

Use a system-owned private Python runtime in releases. `PELAGIA_DESKTOP_PYTHON`
is a development fallback only. The configuration never initializes a database,
applies migrations, or creates SkerryKV storage. It attaches to the services
named by the Pelagia TOML. A managed SkerryKV entry requires an existing trusted
executable and existing `config.toml`; it cannot bootstrap storage.

## Control commands

```bash
/opt/pelagia-runtime/bin/python -m Pelagia.desktop \
  --config /srv/pelagia/pelagia-runtime.json preflight

/opt/pelagia-runtime/bin/python -m Pelagia.desktop \
  --config /srv/pelagia/pelagia-runtime.json start
```

The command emits one JSON response. `status` reports only the runtime's own
process records and is `degraded` when a required API, managed Skerry, or a
configured `restart_policy: "always"` worker is absent. API-created workers
are ledgered separately and are never recreated from this configuration.
During cold startup it remains `starting` until the owned API answers HTTP
`/health/ready` and configured workers have been recorded; an alive PID alone
is never reported as ready. The API readiness budget is 90 seconds and the
detached launcher waits up to 100 seconds.
`drain` submits durable cooperative shutdown requests for its
fixed workers. `stop` drains workers and then signals only children whose PID
and process birth identity still match the runtime ledger. `--force` is a
separate operation for a process that failed to exit; it does not promise a new
scientific checkpoint.

After worker drain, the private API allows five seconds for HTTP connections
to finish, within the supervisor's ten-second API exit budget. Long-lived job
event streams are canceled at that boundary so a connected Client cannot keep
normal Stop waiting indefinitely. Canceled SQLite download responses remove
their owned temporary files in a `finally` block.

```bash
python -m Pelagia.desktop --config /srv/pelagia/pelagia-runtime.json status
python -m Pelagia.desktop --config /srv/pelagia/pelagia-runtime.json drain --reason maintenance
python -m Pelagia.desktop --config /srv/pelagia/pelagia-runtime.json stop --drain-seconds 60
```

The Tauri Server application calls the same boundary. Closing or quitting that
application does not invoke `stop`; stopping the runtime is an explicit action.
Use a launchd, systemd, or Windows service wrapper to relaunch the runtime after
host restart. Each platform service definition must use the same private
interpreter and immutable runtime JSON, with state/data outside the signed app.
The supervisor uses a persistent ownership lock and process-birth identities;
on Windows it uses native process-group handling rather than assuming a console
is available.

An explicit new runtime start clears the previous durable shutdown request for
each configured worker before launching it. Automatic crash recovery preserves
shutdown requests. The fixed CLI operation used for this is
`worker_resume WORKER_ID --stages STAGES` under the selected `PELAGIA_CONFIG`; it clears only
that named worker session and does not launch a process. API-created workers
are not reopened or recreated by this configured-worker startup step.

Workers declared with `restart_policy: "always"` are required baseline
services. Stopping one individually through worker administration can leave the
fixed runtime graph degraded and exhaust its recovery budget. Use the runtime's
Drain/Stop controls for that baseline; an explicit Stop/Start is the reopening
boundary. Workers created through the API use their separate worker controls.

`scripts/stage_desktop_runtime.py` creates a manifest for a release pipeline
that has already built the Pelagia wheel and private interpreter. It does not
resolve packages or modify runtime data at launch.
