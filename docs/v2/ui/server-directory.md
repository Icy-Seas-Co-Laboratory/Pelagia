# Configure the server directory

Set `PELAGIA_SERVER_DIRECTORY` in the Node web process or in the v2 Compose
environment file. Use a JSON array of display names and browser-accessible
API base addresses. The login picker follows the configured order and selects
the first entry on a fresh visit.

```dotenv
PELAGIA_SERVER_DIRECTORY='[{"name":"Lab workspace","url":"/api"},{"name":"Survey archive","url":"https://192.0.2.25/api"}]'
```

Replace the documentation IP address with the API address. Use the API base
path that your ingress serves. A deployment with an empty directory defaults
to `/api`. Existing comma-separated URL configurations still work, with names
derived from the hosts. Include `/api` in a custom configuration to offer the
same-origin proxy alongside remote instances.

The shared directory is visible before login. Use names and addresses
intended for everyone who can reach the UI. Remote servers use HTTPS and must
allow the UI origin through CORS. An HTTPS IP address needs a certificate
valid for that IP. A same-origin HTTPS proxy can front an internal HTTP API.
For local development, loopback HTTP addresses also work when the browser
allows access from the current UI origin.

## Availability and personal entries

The browser checks each address using `GET /health` and `GET /v2/capabilities`
with a three-second timeout. **Available** means the browser reached a healthy
API with the required v2 refinement capability. **Unavailable** means the
check failed or timed out. **Incompatible API** means the health check
succeeded and the API lacked the required capability.

The **+** control saves a name and address in a cookie for that browser and
workspace origin. This makes personal servers available across reloads. To
publish a server for everyone who visits the UI, add it to the deployment
configuration. Credentials and session tokens are kept separately from the directory.

For a Compose deployment behind a separate TLS terminator, set
`PELAGIA_WEB_ORIGIN` to the browser-facing origin, such as
`https://pelagia-ui.test.example.org`. See the
[test-instance deployment guide](../deployment.md#test-instance-workspace).
