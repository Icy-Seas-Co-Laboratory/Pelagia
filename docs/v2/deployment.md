# Optional web deployment

Python, the API, and workers retain their headless install and startup paths.
The SvelteKit workspace has a separate Node image at `apps/web/Dockerfile`.
The build context includes the workspace lockfile, API client, and web source.
The build and runtime image pin Node 24. The runtime uses the built adapter
output and production dependencies.

To opt in on a development installation, combine the existing Compose file
with `deploy/docker/compose.v2.yaml`. Supply the standard stack environment
documented in the [Docker guide](../../deploy/docker/README.md).

```bash
docker compose -f deploy/docker/compose.yaml -f deploy/docker/compose.v2.yaml config --quiet
docker compose -f deploy/docker/compose.yaml -f deploy/docker/compose.v2.yaml up -d --build
```

The overlay serves the workspace at `/` through Caddy and keeps the backend
at `/api`. The Node service reads `PELAGIA_SERVER_DIRECTORY` at runtime and
defaults to the same-origin backend. See the [server directory guide](ui/server-directory.md)
for named entries, remote HTTPS and CORS, and personal additions. Local
development uses `PELAGIA_DEV_API` for the Vite same-origin proxy.

Test migrations on a staging copy with `pelagia migrate-db` and verify schema
readiness before enabling this view. Keep a CPU worker registered for
`versioned_roi_refinement`. Use the original Compose file to select the legacy
view deployment. [Migration and rollback plan](migration-plan.md)

## Serve the workspace below a path

Set `PELAGIA_WEB_BASE_PATH=/pelagia` when building the Node workspace. Preserve
the prefix when forwarding requests to the Node server. Set its `ORIGIN` to the
browser-facing origin and include the browser-facing API address in
`PELAGIA_SERVER_DIRECTORY`, for example
`[{"name":"This Pelagia server","url":"https://demo.pelagia.studio/pelagia-api"}]`.
Run `scripts/pelagia_v2_web_smoke.sh` with the workspace URL and API URL to
check both routes.

## Planned desktop applications

The [Pelagia Server and Pelagia Client plan](desktop-applications-plan.md)
describes separate Tauri applications, service ownership, local/remote client
connections, packaging, and upgrade acceptance. The [desktop beta guide](desktop-beta.md)
documents development and installer assembly; platform/recovery acceptance remains
incomplete. The headless/browser paths documented here remain supported.
The separate Oracle Builder desktop plan is linked from that plan.

## Test-instance workspace

Deploy the browser workspace independently when the API, workers, PostgreSQL,
and storage already run on a test instance. The included proxy serves the UI
and forwards same-origin `/api` requests to the supplied API origin. The
browser sends credentials and bearer tokens to the UI origin.

Copy `deploy/docker/.env.v2.web.example` to a private environment file outside
version control, then set the API origin and image tag:

```bash
install -m 600 deploy/docker/.env.v2.web.example "$HOME/.pelagia-v2-web.env"
"${EDITOR:-vi}" "$HOME/.pelagia-v2-web.env"
```

Its contents should include:

```dotenv
PELAGIA_API_UPSTREAM=https://pelagia-api.test.example.org
# Use /api when this points to an existing Pelagia Caddy ingress.
PELAGIA_API_UPSTREAM_PREFIX=
PELAGIA_BIND_ADDRESS=127.0.0.1
PELAGIA_HTTP_PORT=8081
# Set this to the public UI origin when using a separate TLS terminator.
PELAGIA_WEB_ORIGIN=https://pelagia-ui.test.example.org
PELAGIA_SERVER_DIRECTORY=/api
# Replace with the exact output of `git rev-parse --short HEAD`.
PELAGIA_WEB_IMAGE=pelagia/web:beta-REPLACE_WITH_COMMIT_SHA
```

Build and start the UI with Docker Compose v2.17 or later:

```bash
docker compose --env-file "$HOME/.pelagia-v2-web.env" \
  -f deploy/docker/compose.v2.web.yaml config --quiet
docker compose --env-file "$HOME/.pelagia-v2-web.env" \
  -f deploy/docker/compose.v2.web.yaml up -d --build
./scripts/pelagia_v2_web_smoke.sh http://127.0.0.1:8081
```

Keep the bind address loopback when a TLS terminator routes the public test
hostname to port 8081. The public hostname must forward both `/` and `/api/*`
to this deployment. Set `PELAGIA_WEB_ORIGIN` to the browser-facing origin so
the web server can validate server-directory submissions and set the cookie
over HTTPS. Leave it empty for direct loopback testing. `PELAGIA_API_UPSTREAM`
is an origin without `/api` because
the proxy removes that prefix before forwarding. Leave
`PELAGIA_API_UPSTREAM_PREFIX` empty for a direct API origin. Set it to `/api`
when the upstream is an existing Pelagia Caddy ingress.

Inspect the deployment before inviting testers:

```bash
docker compose --env-file "$HOME/.pelagia-v2-web.env" \
  -f deploy/docker/compose.v2.web.yaml ps
docker compose --env-file "$HOME/.pelagia-v2-web.env" \
  -f deploy/docker/compose.v2.web.yaml logs --tail=100 view proxy
```

Tag each beta image with the source commit before promotion. Record the tag in
the environment file, then run the same `up -d --no-build` command to promote
the reviewed image. Re-run the smoke check after each promotion.

To roll back the UI, stop this Compose project and direct the test hostname to
the previous view deployment.

```bash
docker compose --env-file "$HOME/.pelagia-v2-web.env" \
  -f deploy/docker/compose.v2.web.yaml down
```

The production Node build and Caddy 2.10.2 passed the smoke check with both
direct and `/api`-prefixed upstreams. Compose configuration validation also
passed. Building the images and running the full Compose project still need
verification on a working Docker host.

## CPU and ML workers

Apply migration `0072_preset_ml_handoffs` before starting workers using the
independent preset ML consumer. Keep `segment` CPU workers separate from
`classify` dispatch workers. The development launchers include `classify` and
`PELAGIA_ML_WORKER_COUNT` defaults to one independently of the CPU count. Run one
ML dispatcher for this instance's GPU pool. The example TOML stack includes
`ml-1`; explicit stage counts can describe multiple GPU pools. Oracle Builder,
not Pelagia, owns GPU execution. See [queue and capacity policy](oracle-outage-recovery.md#separate-cpu-and-ml-execution).

Development recipe fingerprints include the executor source. Before upgrading,
inspect queued recipes and safely checkpoint active work. A changed fingerprint
must not resume into the same scientific generation: finish on the exact previous
build or create a linked replacement operation under current fingerprints while
retaining historical products. Do not edit immutable snapshots to bypass this
check. Fingerprint drift is a terminal `implementation_changed` failure rather
than a transient dependency error. An optional-ML stage split alone does not
justify declaring two unknown execution builds equivalent.
