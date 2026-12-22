# Pelagic Registry

Pelagic Registry is a standalone Tauri desktop workspace for curating Oracle Builder SQLite training datasets. A local Python service uses the shared Oracle dataset contract and communicates with the desktop process over standard input and output. A running Pelagia server and the Oracle training runtime are unnecessary.

## Run from the Pelagia checkout

With the sibling `oracle-builder` checkout and Pelagia's managed development environment available, run these commands from the repository root.

```sh
npm ci
uv pip install --python .venv/bin/python -r apps/pelagic-registry/requirements-dev.txt
npm run desktop:dev -w @pelagia/pelagic-registry
```

Create a project in an empty directory and use **Import as collection** to put a managed SQLite copy inside it. **Import folder** previews PNG, JPEG, or TIFF ROIs and top-level metadata documents before building a new dataset. Class-folder labels enter as candidates. Loose folders start unlabeled, and **Add dataset label** can link a new label to the shipped Pelagia Core vocabulary. Use **Open dataset** for intentional edits to an existing compatible working file. Label, review, descriptor, and metadata changes are saved to the active working database when applied. **Export SQLite** writes a complete standalone SQLite snapshot to a new path.

The write boundary is Oracle V1.5 working classification databases. Frozen and Pelagia-preserved archives open for inspection and full preservation export. Pelagia-bound scientific edits require a tested reconciliation path before they can be enabled. The [implementation prompt](../../docs/v2/pelagic-registry-codex-prompt.md) records the broader project scope.

## Verify and bundle

```sh
npm run check -w @pelagia/pelagic-registry
.venv/bin/pytest -q apps/pelagic-registry/service tests/test_pelagic_registry_interchange.py
npx playwright install chromium
npm run test:browser -w @pelagia/pelagic-registry
.venv/bin/python apps/pelagic-registry/scripts/build_service_sidecar.py
npm run desktop:build -w @pelagia/pelagic-registry -- --bundles app
```

The browser scenario uses real Oracle SQLite and the real Python service, with a test adapter in place of Tauri's native dialogs and IPC transport. The PostgreSQL acceptance tests use Pelagia's isolated interchange test schema. The final command produces a macOS `.app` bundle containing the standalone service and its dependencies.
