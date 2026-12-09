# Configure the server directory

## Hosted discovery

The web GUI loads `https://pelagia.studio/discovery.json` before sign-in.
Set `PELAGIA_DISCOVERY_URL` in the Node web process (or Compose environment)
to use another HTTPS document; set it to an empty string to disable discovery.
Source URLs cannot contain user information, query strings or fragments; the
source configuration is kept server-side.
The Node host fetches this deployment-controlled URL without cookies or
authorization, so the document does not need browser CORS headers. Redirects
are rejected. Fetches time out after three seconds, accept at most 128 KiB and
100 entries, and are shared/cached for five minutes (failures for 30 seconds).
Unavailable or invalid discovery falls back to the deployment directory (or
same-origin `/api` when unset) plus personal entries; sign-in reports the failure.

Publish a schema-version-1 document like this:

```json
{
  "schema_version": 1,
  "name": "Icy Seas Pelagia Network",
  "description": "Pelagia instances operated by Icy Seas Co-Laboratory",
  "instances": [
    {
      "name": "Pelagia Demo",
      "description": "Public demonstration and sample datasets",
      "url": "https://demo.pelagia.studio/api",
      "access": ["public"],
      "default": true,
      "credentials": [
        { "name": "Demo Viewer", "username": "demo-viewer", "password": "demo", "role": "viewer" },
        { "name": "Demo Manager", "username": "demo-manager", "password": "demo", "role": "manager" }
      ]
    },
    {
      "name": "Icy Seas Production",
      "url": "http://100.64.0.22/pelagia/api",
      "access": ["vpn", "lan"]
    },
    {
      "name": "Local Workstation",
      "url": "http://localhost:8000",
      "access": ["localhost"]
    }
  ]
}
```

`name` and `instances` are required. Each instance requires `name` and `url`;
`description`, `access`, `default`, and `credentials` are optional. Recognized
access hints are `public`, `vpn`, `lan`, and `localhost`; these describe network
requirements, not authorization or measured availability. Unsupported entries
are omitted with a visible count. HTTP and HTTPS API addresses are supported,
including VPN/LAN hosts without TLS. The discovery document itself still requires
HTTPS. URLs are API bases, so
include `/api` only when the server ingress uses it. Names are limited to 64
characters, addresses to 400, and descriptions to 1000.

The same-origin `/api` connection is always shown first under **Local**. Remote
connections are grouped as **LAN**, **VPN**, **Public**, or **Other** from their
access hints. On a fresh session, Pelagia selects the first `default: true`
discovered instance when available and the local API otherwise. A configured
`PELAGIA_SERVER_DIRECTORY` keeps its first entry selected.
Duplicate normalized URLs keep the first entry: local API, explicit configuration,
discovery, then personal entries. Existing authenticated sessions stay with their
original server.

The `credentials` field accepts an array of up to 20 accounts, each with
`username` and `password`, plus optional `name` and advertised `role` (64
characters each). The original single-account object remains supported. Multiple
accounts appear in a **Demo account** picker; selecting an account clears the
login fields and requires an explicit fill action. Advertised roles are display
hints; permissions come from the authenticated server.

Only publish intentionally public demonstration/guest credentials. Anyone who
can read the document or login page can read them. **Use advertised demo
credentials** fills the selected server's form; the user still clicks **Sign in**.
Switching servers clears both fields. These advertised details are not saved in
personal-directory cookies or session storage. Private passwords and tokens
belong outside this document.

The desktop application's native **Connection** window also loads discovery and
lists advertised servers alongside recent and manual addresses. A directory
`default: true` applies only to fresh preferences, before a manual or recent
selection. Discovery failure leaves manual connection available. HTTP VPN/LAN
endpoints are supported by the native gateway without browser mixed-content
restrictions. The selected endpoint's name, access hints and public accounts
appear on the workspace sign-in page; all workspace requests still use the
private `/api` gateway. Other discovered endpoints cannot bypass that gateway.
Native preferences retain addresses only, never advertised credentials.

## Deployment directory

Set `PELAGIA_SERVER_DIRECTORY` in the Node web process or in the v2 Compose
environment file. Use a JSON array of display names and browser-accessible
API base addresses. The login picker groups the entries by access. It selects
the first configured entry on a fresh visit.

```dotenv
PELAGIA_SERVER_DIRECTORY='[{"name":"Lab workspace","url":"/api"},{"name":"Survey archive","url":"https://192.0.2.25/api"}]'
```

Replace the documentation IP address with the API address. Use the API base
path that your ingress serves. A deployment with an empty directory defaults
to `/api`. Existing comma-separated URL configurations still work, with names
derived from the hosts. The same-origin `/api` connection remains available
alongside remote instances; include it in custom configuration only to supply
a custom label.

The shared directory is visible before login. Use names and addresses
intended for everyone who can reach the UI. Remote servers may use HTTP on
the VPN/LAN and must allow the UI origin through CORS. Connect to that network
before signing in. Browsers may block direct HTTP API requests from an HTTPS
GUI; the selected server shows this limitation. Serve the GUI over HTTP on the
VPN, or use a same-origin proxy with access to the API. An HTTPS API addressed
by IP needs a certificate valid for that IP. Browser private-network policies
can impose further restrictions; a successful directory load is not a
connectivity test for every advertised server.

## Availability and personal entries

The browser checks each address using `GET /health` and `GET /v2/capabilities`
with a three-second timeout. **Available** means the browser reached a healthy
API with the required v2 refinement capability. **Unavailable** means the
check failed or timed out. **Incompatible API** means the health check
succeeded and the API lacked the required capability.

The **+** control saves a name and address in a cookie for that browser and
workspace origin. This makes personal servers available across reloads. To
publish a server for everyone who visits the UI, add it to the deployment
configuration. Personal entries contain only a name and URL; session tokens
are kept separately from the directory.

For a Compose deployment behind a separate TLS terminator, set
`PELAGIA_WEB_ORIGIN` to the browser-facing origin, such as
`https://pelagia-ui.test.example.org`. See the
[test-instance deployment guide](../deployment.md#test-instance-workspace).

## Development validation

Run `npm run desktop:test:discovery` after building the web GUI for the native
Connection-window interaction fixtures and private desktop gateway discovery
regression. Native IPC behavior also has locked Rust tests under
`apps/desktop-client/src-tauri`.

Run `npm run test:discovery -w @pelagia/web` for parser, bounded-fetch, caching
and directory-composition tests. After `npm run build -w @pelagia/web`, run
`npm run test:discovery-ui -w @pelagia/web` for the isolated HTTPS discovery
fixture and Chromium sign-in checks (requires OpenSSL and Playwright Chromium).
Set `PELAGIA_DISCOVERY_SCREENSHOTS` to an output directory to retain light/dark
desktop/mobile screenshots. These fixtures do not establish live remote API
CORS, VPN connectivity or successful authentication against a deployed server.

Set `PELAGIA_DISCOVERY_LIVE=1` for the optional browser smoke check against the
live public discovery document; it lists all current servers and fills the first
demo account without signing in. This is separate from the isolated fixtures.
