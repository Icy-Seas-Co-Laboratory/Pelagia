# Pelagia v2 implementation status

## Phase 0 baseline

The implementation starts from `23b9298` on `main`, with PostgreSQL migrations through `0041_registry_workspace_transfer_job`. The existing API, CLI, worker queue, and Docker entry points remain in place. This work was scoped to the Pelagia checkout. The legacy frontend inventory uses Pelagia's documentation and deploy configuration, so browser behavior and individual PelagiaView components still require verification.

Run `./scripts/test_with_postgres.sh -q -ra` from the repository root. The script starts a disposable PostgreSQL cluster with a private Unix socket and runs the existing test suite against it. PostgreSQL tests create their own schemas, and the main storage fixture uses an in-memory, SHA-256-addressed payload adapter. The Docker stack specifies PostgreSQL 16; the local baseline uses PostgreSQL 18.4. This fixture does not exercise deployed SkerryKV, Oracle Builder, or PelagiaView.

The unchanged backend passed 1,006 tests in 47.61 seconds. One JPEG XS test skipped because the installed `imagecodecs` lacks the codec. Pytest reported deprecation warnings for Starlette's HTTPX TestClient integration and for `fork()` in a multi-threaded process. This is a functional test baseline. Representative performance benchmarks remain pending.

- [Baseline capabilities and acceptance matrix](baseline-inventory.md)
- [Migration and rollback plan](migration-plan.md)
- [Generation scope and historical lineage](decisions/0001-generation-scope.md)

## Roadmap

| Phase | State | Acceptance dependency |
| --- | --- | --- |
| 0. Baseline and migration design | Repository baseline complete | Live dependency, legacy browser, and representative-scale checks remain open. |
| 1. Versioned products and declarative runs | In progress | Existing refined ROI publication is fenced. Exact stage input binding, retained generations, and transactional profile activation are pending. |
| 2. API and frozen selections | Pending | Typed reads and submissions need durable run and generation identities. |
| 3. Persistent workspace | Pending | Verify the first browser workflow against the real v2 API. |
| 4. Import and Process | Pending | Port source discovery, registration and processing controls against tested services. |
| 5. Review and datasets | Pending | Unify curation and Registry while preserving reviewed identities and frozen revisions. |
| 6. Analytical exports | Pending | Reuse query and transformation semantics and pin reproducible inputs. |
| 7. Storage and archive | Pending | Verify full project round-trip and shared payload retention before enabling detach. |
| 8. Deployment and cutover readiness | Pending | Assess compatibility, recovery, accessibility and representative performance. |

## Phase 1 checkpoints

The existing refinement worker now checks the project, worker, job stage, and current lease at the end of the refined ROI metadata transaction. Pause, cancellation, and lease expiry roll back new rows and their refinement queue projection. Successful retry retains the original output UUIDs. Payload writes can precede a rejected transaction. Continuity publication, other scientific stages, and job completion remain separate boundaries.

`./scripts/test_with_postgres.sh -q tests/test_postgres.py tests/test_workers.py -k 'refinement and (publication or handler)'` passed 13 tests, with 115 deselected.
