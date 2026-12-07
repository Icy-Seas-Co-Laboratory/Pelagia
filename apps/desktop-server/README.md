# Pelagia Server desktop manager

This Tauri application manages a local Pelagia runtime through the fixed
`python -m Pelagia.desktop` command contract. It does not accept shell command
text, attach to a process by port/PID, or persist administrator bearer tokens.

## Development

Install the workspace dependencies, then provide a runtime configuration:

```bash
npm install
npm run dev -w @pelagia/desktop-server
```

In **Configuration**, choose an absolute Python executable and an absolute
runtime configuration JSON file. For a beta bundle, the app first looks for the
staged Python runtime at `runtime/bin/python` (or `python.exe` on Windows).
For development only, `PELAGIA_DESKTOP_PYTHON` may point to an absolute private
runtime interpreter.

The runtime commands are `preflight`, `start`, `status`, `drain`, and `stop`.
They own only services declared in the config. PostgreSQL, Oracle Builder and
other externally managed endpoints remain attached dependencies and are never
stopped by this application.

The manager hides on window close and its tray **Quit manager** action leaves
the runtime running. Use **Stop server** to request the explicit cooperative
drain/stop sequence. Worker controls require an in-memory system-administrator
token for the selected API endpoint.

**Run at sign-in** is an explicit, user-scoped action. It installs the fixed
runtime supervisor through launchd, systemd-user, or Task Scheduler using the
selected existing runtime configuration; it is never installed on first run.

## Beta packaging

The Rust shell has separate macOS, Linux, and Windows bundle targets through
Tauri. Release staging must add the tested private Python runtime beneath the
application resources, including `runtime-manifest.json`. Building the shell
without staged resources is intentionally refused unless the development-only
external-runtime override is set. A shell bundle is not evidence that PostgreSQL,
SkerryKV, codecs, Oracle Builder, or a Python scientific runtime are available
on that host.
