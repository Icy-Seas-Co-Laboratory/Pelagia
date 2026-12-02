# Optional web deployment

Python, the API, and workers retain their headless install and startup paths.
The SvelteKit workspace has a separate Node image at `apps/web/Dockerfile`.
The build context includes the workspace lockfile, API client, and web source.
The runtime uses the built adapter output and production dependencies.

To opt in on a development installation, combine the existing Compose file
with `deploy/docker/compose.v2.yaml`. Supply the standard stack environment
documented in the [Docker guide](../../deploy/docker/README.md).

```bash
docker compose -f deploy/docker/compose.yaml -f deploy/docker/compose.v2.yaml config --quiet
docker compose -f deploy/docker/compose.yaml -f deploy/docker/compose.v2.yaml up -d --build
```

The overlay serves the workspace at `/` through Caddy and keeps the backend
at `/api`. `PELAGIA_SERVER_DIRECTORY` is a runtime comma-separated list of
browser-accessible API bases intended for display before login. The server
publishes the validated list and the browser makes its own availability
requests. A standalone Node deployment can connect to these instances through
their configured CORS policy. Local development uses `PELAGIA_DEV_API` for the
Vite same-origin proxy.

Test migrations on a staging copy with `pelagia migrate-db` and verify schema
readiness before enabling this view. Keep a CPU worker registered for
`versioned_roi_refinement`. Use the original Compose file to select the legacy
view deployment. [Migration and rollback plan](migration-plan.md)

Local validation covers a standalone Node runtime, the effective Compose
configuration, and the separate headless Python wheel. The container build,
combined live services, performance benchmarks, and deployment rollback
drills remain acceptance gates.
