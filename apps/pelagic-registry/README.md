# Pelagic Registry

Pelagic Registry is a standalone Tauri desktop workspace for curating Oracle Builder SQLite training datasets. A local Python service uses the shared Oracle dataset contract and communicates with the desktop process over standard input and output. A running Pelagia server and the Oracle training runtime are unnecessary.

## Run from the Pelagia checkout

With the sibling `oracle-builder` checkout and Pelagia's managed development environment available, run these commands from the repository root.

```sh
npm ci
uv pip install --python .venv/bin/python -r apps/pelagic-registry/requirements-dev.txt
npm run desktop:dev -w @pelagia/pelagic-registry
```

Create a project in an empty directory and use **Import as collection** to put a managed SQLite copy inside it. **Import folder** previews PNG, JPEG, or TIFF ROIs and top-level metadata documents before building a new dataset. Class-folder labels enter as candidates. Loose folders start unlabeled, and **Add dataset label** can link a new label to the shipped Pelagia Core vocabulary. Use **Open dataset** for intentional edits to an existing compatible working file. Label, review, descriptor, and metadata changes are saved to the active working database when applied. **Save a Copy** writes a complete standalone SQLite snapshot to a new path.

Working Oracle V1.5 classification datasets and supported Pelagia-bound classification archives are editable. Registry checks Pelagia bindings and reconciles classification, reviews, descriptors, and flags atomically. Use **Create training release** for a frozen Oracle checkpoint and **Fork working copy** to edit a new revision of a frozen dataset. Native working mask-refinement files support pixel-aligned truth-mask revision with candidate overlays. Registry keeps previously recorded ROI geometry and revision history available for inspection. Bound mask archives and unsupported preservation records support inspection and full preservation export. The [roadmap](../../docs/v2/pelagic-registry-roadmap.md) records the broader scope.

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

## Profiles, display, and evidence

Choose or create a local curator profile when Registry starts. Its name is used
for new curation events. **Settings** holds display preferences and
**Keys** opens the shortcut editor directly. Preferences persist per profile.
TOML import applies the display settings and key bindings to the active profile.
TOML export contains preferences only. It excludes curator identities, project
paths, and dataset records.

The gallery shows scale bars in source pixels when raster dimensions and display
space permit. **Original pixels** resets to one source pixel per display pixel.
The gallery scale slider sizes the previews in **Fit tiles** and changes source
pixel magnification in **Original pixels**. Image inversion applies to the
intensity image separately from masks, overlays, and stored ROI data.

The taxonomy browser groups class names on underscores or whitespace. Selecting
a branch includes its descendants. Registry preserves each original label name.
Filters update as you edit them. **Apply filters** and Enter apply them immediately.

Model evidence appears in gallery, table, and inspector views. The model-run
filter scopes the evidence and score sorts to a specific inference run. Scores
sort by the highest value stored in completed runs within the selected scope.
Prototype and nearest-neighbor similarity are separate measurements. Conflict
badges indicate differing predicted labels across completed runs. A workspace-wide
evidence display switch is available in Settings.

## Display order, saved views, and metadata

The results toolbar orders the filtered SQLite population before loading a
page. Dataset order follows insertion order. Size uses stored bounding-box area,
and byte size uses the embedded image payload length. Mean grayscale is computed
on the stored ROI raster in its native intensity range, without applying display
inversion or per-image contrast scaling. Entries whose raster cannot be decoded
sort last. The same random seed is used across pages and saved views until
**Reshuffle** is pressed.

**Views** opens project-level saved views as tabs. Each tab retains its own
query, order, collection scope, and gallery or table layout during the session.

**Metadata and provenance** validates TOML while you type and shows a read-only
preview of the values to be saved. The scientific metadata template is available
within the dialog. Saving merges supplied metadata fields, leaving omitted
stored values in place.

## Edit history and database copies

**Dataset → Edit History** lists recorded edits and recovery checkpoints for
the open database. **Save checkpoint** records a named point. Registry also
saves a session-start checkpoint before the first curation write to each
working database during an app session. Checkpoints use local app storage and
contain a full SQLite copy, including image payloads.

**Revert this session** and **Restore as a copy** ask where to save the restored
SQLite file, then open that file for editing. The original retains its edits
and history. For an individual ROI, open **History → View full ROI history**
and choose **Restore classification** beside a recorded revision. Registry
records the restoration in the edit history. Dataset-wide recovery is
available at recorded checkpoints.

In a native working classification or mask-refinement database, use
**Actions → Delete ROI from dataset** for the focused ROI or the active
selection. Confirm the count to remove those records from the SQLite file
and every collection in it. Registry saves a local pre-deletion checkpoint.
Find the deletion in **Edit History** and use its checkpoint to open a recovered
SQLite copy.

**Save a Copy** saves the complete SQLite database. **Export a Copy** exports
the active collection, or the complete database in All items. The curation
menu also offers **Export Selection as a Copy**. Ordinary copies leave the
current database open for further edits.

**Metadata and provenance** opens the scientific TOML editor with separate
tables for nested sections and repeated records. **Save display name** keeps
a local alias for the dataset on this computer. Clear the alias and save to
use the database name again.

The **Label distribution** tab defaults to the active collection and can show
any collection or the whole dataset. It counts current accepted and candidate
classifications and includes unlabeled ROIs in the percentage denominator.
Each class's imbalance ratio compares its count with the largest class in the
same scope. Classes with zero members have no finite ratio. Select a column
heading to sort the table.
