#!/usr/bin/env python3
"""Local JSON-lines service for the Pelagic Registry desktop application.

The service deliberately uses Oracle Builder's public V1 schema contract. Paths
are supplied by the Tauri host after user selection, so this module does no
directory discovery outside the requested project or dataset path.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import tomllib
import uuid
from collections.abc import Callable
from contextlib import closing
from functools import lru_cache, partial
from importlib import resources
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets.metadata import (
    METADATA_SUFFIXES,
    parse_metadata_document,
)
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository
from oracle_data_contracts.datasets.schema import (
    DatasetSchemaError,
    dataset_fingerprint,
    initialize_database,
    read_dataset_info,
    utc_now,
    validate_database,
)
from oracle_data_contracts.datasets.taxonomy import (
    import_taxonomy_concepts,
    map_classification_label_to_concept,
    taxonomy_concept_id,
)
from oracle_data_contracts.datasets.workspace import (
    add_classification_annotation_review,
    add_descriptor_definition,
    add_item_descriptor_annotation,
)

PROJECT_FILE = "pelagic-registry-project.json"
CORE_TAXONOMY_FILENAME = "taxonomy_0.1.1.toml"
RASTER_SUFFIXES = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
# Oracle's encoded-image decoder supports these formats in a training dataset.
ORACLE_RASTERS = {
    "JPEG": ("jpeg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "TIFF": ("tif", "image/tiff"),
}


class ServiceError(ValueError):
    pass


def _path(value: str) -> Path:
    path = Path(value).expanduser().resolve()
    if not str(value).strip():
        raise ServiceError("A path is required")
    return path


def _connection(
    path: Path, *, writable: bool = False, native_revision: bool = False
) -> sqlite3.Connection:
    mode = "rw" if writable else "ro"
    connection = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA foreign_keys = ON")
        if writable:
            connection.execute("BEGIN IMMEDIATE")
            if native_revision:
                info = _assert_dataset_readable(connection)
                if info["lifecycle"] != "working" or _has_pelagia_extension(connection):
                    raise ServiceError(
                        "This operation requires a native working dataset"
                    )
            else:
                _assert_writable(connection)
            from registry_history import before_edit

            before_edit(path, connection)
        return connection
    except Exception:
        connection.close()
        raise


def _has_pelagia_extension(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name IN ('pelagia_extension_manifest','pelagia_extension_records','pelagia_extension_payloads')"
        ).fetchone()
        is not None
    )


def _read_only_reason(
    connection: sqlite3.Connection, info: dict[str, Any]
) -> str | None:
    if info["lifecycle"] != "working":
        return (
            f"Dataset is {info['lifecycle']!r}. Create a working copy before editing."
        )
    if info["dataset_type"] != "classification":
        return "Classification controls are unavailable in mask-refinement datasets."
    if _has_pelagia_extension(connection):
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'"
            )
        }
        if (
            not {
                "pelagia_extension_manifest",
                "pelagia_extension_records",
                "pelagia_extension_payloads",
            }
            <= tables
        ):
            return "This Pelagia-preserved archive is read-only because its preservation tables are incomplete."
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(pelagia_extension_manifest)"
            )
        }
        if not {"schema_name", "schema_version", "manifest_json"} <= columns:
            return "This Pelagia-preserved archive is read-only because its manifest is unsupported."
        manifest = connection.execute(
            "SELECT schema_name,schema_version,manifest_json FROM pelagia_extension_manifest WHERE singleton=1"
        ).fetchone()
        if manifest is None or tuple(manifest)[:2] != ("pelagia_roi_archive", "1.0"):
            return "This Pelagia-preserved archive is read-only because its manifest is unsupported."
        try:
            data = json.loads(manifest["manifest_json"])
        except (ValueError, TypeError):
            return "This Pelagia-preserved archive is read-only because its manifest is invalid."
        if not isinstance(data, dict) or data.get("task") != "classification":
            return "This Pelagia-preserved archive is read-only because its task declaration is unsupported."
    return None


def _assert_writable(connection: sqlite3.Connection) -> dict[str, Any]:
    info = _assert_dataset_readable(connection)
    reason = _read_only_reason(connection, info)
    if reason is not None:
        raise ServiceError(reason)
    return info


def _edit_fingerprint(connection: sqlite3.Connection, fingerprint: str) -> str:
    event = connection.execute(
        "SELECT event_id FROM dataset_events WHERE event_type LIKE 'pelagic_registry.%' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if event is None:
        return fingerprint
    return hashlib.sha256(f"{fingerprint}:{event['event_id']}".encode()).hexdigest()


def _open_info(path: Path) -> dict[str, Any]:
    from registry_history import available as checkpoint_available

    connection = _connection(path)
    try:
        report = validate_database(connection)
        if not report["valid"]:
            raise ServiceError(
                "Dataset does not satisfy the Oracle Builder V1 contract: "
                + "; ".join(report["errors"])
            )
        info = read_dataset_info(connection)
        reason = _read_only_reason(connection, info)
        fingerprint = dataset_fingerprint(connection)
        preserved = _has_pelagia_extension(connection)
        return {
            **info,
            "path": str(path),
            "fingerprint": fingerprint,
            "edit_fingerprint": _edit_fingerprint(connection, fingerprint),
            "pelagia_preserved": preserved,
            "editable": reason is None,
            "read_only_reason": reason,
            "can_edit_mask": info["dataset_type"] == "mask_refinement"
            and info["lifecycle"] == "working"
            and not preserved,
            "can_fork": info["lifecycle"] == "frozen",
            "can_release": info["lifecycle"] == "working",
            "can_delete_rois": checkpoint_available() and info["lifecycle"] == "working"
            and not preserved,
        }
    finally:
        connection.close()


def _event(
    connection: sqlite3.Connection,
    info: dict[str, Any],
    event_type: str,
    actor: str | None,
    details: dict[str, Any],
) -> None:
    connection.execute(
        """INSERT INTO dataset_events
        (event_id,dataset_id,revision_id,event_type,created_at,actor,details_json)
        VALUES (?,?,?,?,?,?,?)""",
        (
            str(uuid.uuid4()),
            info["dataset_id"],
            info["revision_id"],
            event_type,
            utc_now(),
            actor,
            json.dumps(details, sort_keys=True),
        ),
    )


def create_project(params: dict[str, Any]) -> dict[str, Any]:
    root = _path(params["path"])
    name = str(params["name"]).strip()
    shortname = str(params["shortname"]).strip()
    if not name or not shortname:
        raise ServiceError("Project name and shortname are required")
    if root.exists():
        if not root.is_dir() or (root / PROJECT_FILE).exists() or any(root.iterdir()):
            raise ServiceError(
                "Choose an empty folder that does not already contain a Pelagic Registry project"
            )
    else:
        root.mkdir(parents=True)
    project = {
        "schema": "pelagic-registry-project.v1",
        "project_id": str(uuid.uuid4()),
        "name": name,
        "shortname": shortname,
        "description": str(params.get("description") or ""),
        "datasets": [],
        "created_at": utc_now(),
    }
    _save_project(root, project)
    return {**project, "path": str(root)}


def _folder_inventory(root: Path, requested_mode: str) -> dict[str, Any]:
    if not root.is_dir():
        raise ServiceError("Choose an image folder")
    if requested_mode not in {
        "auto",
        "class_folders",
        "unlabeled",
        "collections",
        "source_groups",
    }:
        raise ServiceError(
            "Choose automatic, class folders, unlabeled, collections, or source groups"
        )
    image_paths = [
        path
        for path in sorted(root.rglob("*"))
        if path.suffix.lower() in RASTER_SUFFIXES
    ]
    errors: list[str] = []
    images: list[dict[str, Any]] = []
    try:
        import numpy as np
        from PIL import Image
    except ImportError as exc:
        raise ServiceError(
            "Folder image import requires Pillow in the desktop service environment"
        ) from exc
    for path in image_paths:
        relative = path.relative_to(root).as_posix()
        try:
            payload = _source_bytes(path, root)
            with Image.open(io.BytesIO(payload)) as image:
                if image.format not in ORACLE_RASTERS:
                    raise ValueError(
                        "Oracle training images must be PNG, JPEG, or TIFF"
                    )
                encoding, media_type = ORACLE_RASTERS[image.format]
                raster = np.asarray(image)
                shape = list(raster.shape)
                dtype = raster.dtype.str
            if len(shape) not in {2, 3} or (
                len(shape) == 3 and shape[2] not in {1, 3, 4}
            ):
                raise ValueError("unsupported raster dimensions or channel count")
            images.append(
                {
                    "path": path,
                    "relative": relative,
                    "encoding": encoding,
                    "media_type": media_type,
                    "shape": shape,
                    "dtype": dtype,
                    "class": None,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            errors.append(f"{relative}: {exc}")
    if not images:
        errors.append("No recognized raster images were found")
    documents = []
    for path in _top_level_metadata_paths(root):
        try:
            digest = hashlib.sha256(_source_bytes(path, root)).hexdigest()
            parsed = parse_metadata_document(path)
            if hashlib.sha256(_source_bytes(path, root)).hexdigest() != digest:
                raise ValueError("metadata changed while it was read")
            documents.append({**parsed, "source_digest": digest})
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}: {exc}")
    immediate_dirs = {
        image["relative"].split("/", 1)[0]
        for image in images
        if "/" in image["relative"]
    }
    has_root_images = any("/" not in image["relative"] for image in images)
    inferred_mode = (
        "class_folders"
        if images
        and not has_root_images
        and len(immediate_dirs) >= 1
        and all("/" in image["relative"] for image in images)
        else "unlabeled"
    )
    mode = inferred_mode if requested_mode == "auto" else requested_mode
    if mode == "class_folders" and (
        has_root_images or any("/" not in image["relative"] for image in images)
    ):
        raise ServiceError(
            "Class-folder import requires every image to be below a top-level class folder"
        )
    if mode == "class_folders":
        for image in images:
            image["class"] = image["relative"].split("/", 1)[0]
    if mode in {"collections", "source_groups"}:
        for image in images:
            image["group"] = (
                image["relative"].split("/", 1)[0]
                if "/" in image["relative"]
                else "Ungrouped"
            )
    groups: dict[str, list[str]] = {}
    for image in images:
        groups.setdefault(image["sha256"], []).append(image["relative"])
    duplicates = [paths for paths in groups.values() if len(paths) > 1]
    token_payload = [
        {"relative": image["relative"], "sha256": image["sha256"]} for image in images
    ]
    token_payload.extend(
        {"metadata": doc["source_filename"], "sha256": doc["source_digest"]}
        for doc in documents
    )
    token = hashlib.sha256(
        json.dumps({"mode": mode, "files": token_payload}, sort_keys=True).encode(
            "utf-8"
        )
    ).hexdigest()
    return {
        "root": root,
        "mode": mode,
        "images": images,
        "classes": sorted(
            {image["class"] for image in images if image["class"] is not None}
        ),
        "errors": errors,
        "duplicates": duplicates,
        "documents": documents,
        "preview_token": token,
    }


def _folder_preview(inventory: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_path": str(inventory["root"])
        if inventory["root"] is not None
        else None,
        "groups": sorted(
            {image["group"] for image in inventory["images"] if image.get("group")}
        ),
        "mode": inventory["mode"],
        "image_count": len(inventory["images"]),
        "classes": inventory["classes"],
        "unlabeled_count": sum(image["class"] is None for image in inventory["images"]),
        "duplicate_groups": inventory["duplicates"],
        "errors": inventory["errors"],
        "metadata_documents": [
            doc["source_filename"] for doc in inventory["documents"]
        ],
        "preview_token": inventory["preview_token"],
    }


def _source_bytes(path: Path, root: Path) -> bytes:
    if (
        path.is_symlink()
        or not path.resolve(strict=True).is_relative_to(root)
        or not path.is_file()
    ):
        raise ValueError("expected a regular file inside the chosen image folder")
    return path.read_bytes()


def _top_level_metadata_paths(root: Path) -> list[Path]:
    return [
        path
        for path in sorted(root.iterdir())
        if path.is_file() and path.suffix.lower() in METADATA_SUFFIXES
    ]


def _insert_folder_metadata_documents(
    connection: sqlite3.Connection, documents: list[dict[str, Any]], dataset_id: str
) -> None:
    for parsed in documents:
        connection.execute(
            """INSERT INTO metadata_documents(document_id,dataset_id,name,source_filename,source_format,parsed_json,raw_text,sha256,created_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                str(uuid.uuid4()),
                dataset_id,
                parsed["metadata_name"],
                parsed["source_filename"],
                parsed["source_format"],
                parsed["metadata_json"],
                parsed["raw_text"],
                parsed["sha256"],
                utc_now(),
            ),
        )


def _build_and_publish(destination: Path, build: Callable[[Path], None]) -> None:
    if destination.exists():
        raise ServiceError("Dataset destination already exists")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        build(temporary)
        with closing(sqlite3.connect(temporary)) as connection:
            report = validate_database(connection)
        if not report["valid"]:
            raise ServiceError(
                "Staged dataset is invalid: " + "; ".join(report["errors"])
            )
        os.link(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def _save_project(root: Path, project: dict[str, Any]) -> None:
    target = root / PROJECT_FILE
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{PROJECT_FILE}.", suffix=".tmp", dir=root
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {key: value for key, value in project.items() if key != "path"},
                    indent=2,
                    sort_keys=True,
                )
                + "\n"
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, target)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _catalog_entry(
    dataset: dict[str, Any], path: str, *, managed: bool
) -> dict[str, Any]:
    return {
        "dataset_id": dataset["dataset_id"],
        "revision_id": dataset["revision_id"],
        "path": path,
        "managed": managed,
        "name": dataset["name"],
        "title": dataset.get("title"),
        "dataset_type": dataset["dataset_type"],
        "imported_at": utc_now(),
        "fingerprint": dataset["fingerprint"],
    }


def _catalog_path(path: Path, project_root: Path) -> str:
    return str(path.relative_to(project_root) if path.is_relative_to(project_root) else path)


def open_project(params: dict[str, Any]) -> dict[str, Any]:
    root = _path(params["path"])
    try:
        project = json.loads((root / PROJECT_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ServiceError(
            "This folder does not contain a Pelagic Registry project"
        ) from exc
    if project.get("schema") != "pelagic-registry-project.v1":
        raise ServiceError("Unsupported Pelagic Registry project format")
    return {**project, "path": str(root)}


def create_dataset(params: dict[str, Any]) -> dict[str, Any]:
    path = _path(params["path"])
    if path.exists():
        raise ServiceError("Dataset destination already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        initialize_database(
            connection,
            "classification",
            name=str(params["name"]),
            title=params.get("title"),
            description=params.get("description"),
            version=params.get("version"),
            metadata=params.get("metadata"),
        )
        connection.commit()
    finally:
        connection.close()
    return _open_info(path)


def create_collection_file(params: dict[str, Any]) -> dict[str, Any]:
    from registry_collections import ensure_dataset_collection

    destination = _path(params["destination"])
    name = str(params.get("name") or "").strip()
    metadata = params.get("metadata", {})
    if not name or not isinstance(metadata, dict):
        raise ServiceError("A collection name and valid metadata object are required")
    project_root = _path(params["project_path"]) if params.get("project_path") else None
    project = open_project({"path": str(project_root)}) if project_root else None

    def build(temporary: Path) -> None:
        with closing(sqlite3.connect(temporary)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            initialize_database(connection, "classification", name=name)
            ensure_dataset_collection(connection, name=name, actor=params.get("actor"), metadata=metadata)
            connection.commit()

    _build_and_publish(destination, build)
    result = {"dataset": _open_info(destination)}
    if project_root is not None and project is not None:
        project["datasets"].append(
            _catalog_entry(result["dataset"], _catalog_path(destination, project_root), managed=True)
        )
        try:
            _save_project(project_root, project)
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        result["project"] = project
    return result


def preview_folder_import(params: dict[str, Any]) -> dict[str, Any]:
    """Inspect a selected image directory without making a dataset."""
    root = _path(params["source_path"])
    mode = str(params.get("mode", "auto"))
    inventory = _folder_inventory(root, mode)
    return _folder_preview(inventory)


def import_folder(params: dict[str, Any]) -> dict[str, Any]:
    """Build and catalog a new managed classification dataset from one folder."""
    root = _path(params["source_path"])
    return _import_raster_inventory(
        params, _folder_inventory(root, str(params.get("mode", "auto")))
    )


def preview_images_import(params: dict[str, Any]) -> dict[str, Any]:
    from registry_image_inputs import selected_inputs

    return _folder_preview(selected_inputs(params.get("source_paths")))


def import_images(params: dict[str, Any]) -> dict[str, Any]:
    from registry_image_inputs import selected_inputs

    return _import_raster_inventory(params, selected_inputs(params.get("source_paths")))


def _import_raster_inventory(
    params: dict[str, Any], inventory: dict[str, Any]
) -> dict[str, Any]:
    from registry_collections import add_members, create_collection, ensure_dataset_collection
    from registry_image_inputs import read_image_input

    project_root = _path(params["project_path"])
    project = open_project({"path": str(project_root)})
    root = inventory["root"]
    expected_token = params.get("preview_token")
    if expected_token is not None and expected_token != inventory["preview_token"]:
        raise ServiceError(
            "The image sources changed after preview. Inspect them again before importing"
        )
    if inventory["errors"]:
        raise ServiceError(
            "Import has unreadable inputs: " + "; ".join(inventory["errors"][:5])
        )
    duplicates = inventory["duplicates"]
    duplicate_policy = str(params.get("duplicate_policy", "error"))
    if duplicate_policy not in {"error", "allow", "skip"}:
        raise ServiceError("duplicate_policy must be error, allow, or skip")
    if duplicates and duplicate_policy == "error":
        raise ServiceError(
            "Import has duplicate encoded image content. Choose to keep or skip duplicates"
        )
    dataset_name = str(
        params.get("name") or (root.name if root is not None else "Selected images")
    ).strip()
    if not dataset_name:
        raise ServiceError("A dataset name is required")
    dataset_id = str(uuid.uuid4())
    destination = _import_destination(params, project_root, dataset_id)

    def build(temporary: Path) -> None:
        connection = sqlite3.connect(temporary)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            initialize_database(
                connection,
                "classification",
                dataset_id=dataset_id,
                name=dataset_name,
                title=params.get("title"),
                description=params.get("description"),
                version=params.get("version"),
                metadata={
                    "pelagic_registry": {
                        "source_folder": root.name if root is not None else None,
                        "import_mode": inventory["mode"],
                    }
                },
            )
            repository = SQLiteDatasetRepository(connection)
            label_ids: dict[str, str] = {}
            for index, label in enumerate(inventory["classes"]):
                label_ids[label] = repository.add_classification_label(
                    index,
                    label,
                    metadata={"pelagic_registry": {"imported_from_folder": True}},
                )
            seen = set()
            all_items = []
            groups: dict[str, list[str]] = {}
            for image in inventory["images"]:
                payload = read_image_input(image["path"], root)
                if hashlib.sha256(payload).hexdigest() != image["sha256"]:
                    raise ServiceError(
                        f"{image['relative']} changed during import. Inspect the sources again"
                    )
                if duplicate_policy == "skip" and image["sha256"] in seen:
                    continue
                seen.add(image["sha256"])
                asset = repository.add_asset(
                    payload,
                    encoding=image["encoding"],
                    media_type=image["media_type"],
                    shape=image["shape"],
                    dtype=image["dtype"],
                    original_filename=image["relative"],
                )
                item_id = repository.add_item(
                    source_key=image["relative"],
                    metadata={
                        "pelagic_registry": {
                            "source_relative_path": image["relative"],
                            **(
                                {"source_group": image["group"]}
                                if inventory["mode"] == "source_groups"
                                else {}
                            ),
                        }
                    },
                    image_shape=image["shape"],
                )
                connection.execute(
                    "INSERT INTO classification_items(item_id,image_asset_id) VALUES (?,?)",
                    (item_id, asset.asset_id),
                )
                all_items.append(item_id)
                if inventory["mode"] == "collections":
                    groups.setdefault(image["group"], []).append(item_id)
                if image["class"] is not None:
                    label_id = label_ids[image["class"]]
                    annotation_id = str(uuid.uuid4())
                    connection.execute(
                        """INSERT INTO classification_annotations(annotation_id,item_id,label_id,created_at,annotator,source,confidence,status,is_current,parent_annotation_id,notes,metadata_json)
                        VALUES(?,?,?,?,NULL,'folder_import',NULL,'candidate',1,NULL,NULL,?)""",
                        (
                            annotation_id,
                            item_id,
                            label_id,
                            utc_now(),
                            json.dumps(
                                {
                                    "pelagic_registry": {
                                        "source_relative_path": image["relative"]
                                    }
                                },
                                sort_keys=True,
                            ),
                        ),
                    )
            _insert_folder_metadata_documents(
                connection, inventory["documents"], repository.info["dataset_id"]
            )
            for name, members in groups.items():
                if name.casefold() == dataset_name.casefold() and set(members) == set(all_items):
                    continue
                collection = create_collection(
                    connection, name=name, actor=params.get("actor")
                )
                if members:
                    add_members(
                        connection,
                        collection["collection_id"],
                        members,
                        actor=params.get("actor"),
                    )
            ensure_dataset_collection(connection, name=dataset_name, actor=params.get("actor"))
            _event(
                connection,
                repository.info,
                "pelagic_registry.images_imported",
                params.get("actor"),
                {
                    "source_folder": root.name if root is not None else None,
                    "mode": inventory["mode"],
                    "items": len(all_items),
                    "duplicate_policy": duplicate_policy,
                    "duplicates": duplicates,
                },
            )
            connection.commit()
        finally:
            connection.close()

    _build_and_publish(destination, build)
    dataset = _open_info(destination)
    project["datasets"].append(
        _catalog_entry(
            dataset, _catalog_path(destination, project_root), managed=True
        )
    )
    try:
        _save_project(project_root, project)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return {
        "project": open_project({"path": str(project_root)}),
        "dataset": dataset,
        "import": _folder_preview(inventory),
    }


def inspect_dataset(params: dict[str, Any]) -> dict[str, Any]:
    return _open_info(_path(params["path"]))


def prepare_dataset(params: dict[str, Any]) -> dict[str, Any]:
    """Open a dataset for curation and initialize its containing collection."""
    from registry_collections import ensure_dataset_collection

    path = _path(params["path"])
    info = _open_info(path)
    native_mask = bool(info["can_edit_mask"])
    if not info["editable"] and not native_mask:
        return info
    name = str(info.get("title") or info.get("name") or path.stem).strip() or path.stem
    try:
        with closing(_connection(path, writable=True, native_revision=native_mask)) as connection:
            ensure_dataset_collection(connection, name=name, actor=params.get("actor"))
            connection.commit()
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", 0) & 0xff != sqlite3.SQLITE_READONLY:
            raise
        return {**info, "editable": False, "can_delete_rois": False, "read_only_reason": "The SQLite file is read-only."}
    return info


def saved_views(params: dict[str, Any]) -> dict[str, Any]:
    from registry_views import list_saved_views

    project = open_project({"path": params["project_path"]})
    with closing(_connection(_path(params["path"]))) as connection:
        return {
            "views": list_saved_views(
                project["path"], _assert_dataset_readable(connection)["dataset_id"]
            )
        }


def save_view(params: dict[str, Any]) -> dict[str, Any]:
    from registry_views import save_view as store

    project = open_project({"path": params["project_path"]})
    with closing(_connection(_path(params["path"]))) as connection:
        dataset_id = _assert_dataset_readable(connection)["dataset_id"]
    return store(
        project["path"],
        dataset_id,
        **{
            key: params[key]
            for key in (
                "name",
                "query",
                "sort",
                "layout",
                "columns",
                "collection_id",
                "view_id",
            )
            if key in params
        },
    )


def _requested_filters(params: dict[str, Any]) -> dict[str, Any]:
    filters = params.get("filters") or {}
    if not isinstance(filters, dict):
        raise ServiceError("Filters must be an object")
    result = dict(filters)
    if params.get("collection_id"):
        result["collection_id"] = params["collection_id"]
    if params.get("query") and not result.get("text"):
        result["text"] = params["query"]
    return result


def freeze_selection(params: dict[str, Any]) -> dict[str, Any]:
    from registry_views import create_selection_snapshot

    with closing(_connection(_path(params["path"]), writable=True)) as connection:
        _assert_expected_fingerprint(connection, params)
        result = create_selection_snapshot(
            connection,
            filters=_requested_filters(params),
            sort=str(params.get("sort", "updated_desc")),
        )
        connection.commit()
        if params.get("include_item_ids") is not True:
            result.pop("item_ids")
        return result


def select_matching_items(params: dict[str, Any]) -> dict[str, Any]:
    from registry_views import matching_item_ids

    with closing(_connection(_path(params["path"]))) as connection:
        connection.execute("BEGIN")
        _assert_dataset_readable(connection)
        _assert_expected_fingerprint(connection, params)
        return {"item_ids": matching_item_ids(
            connection, _requested_filters(params), str(params.get("sort", "dataset_order"))
        )}


def compare_datasets(params: dict[str, Any]) -> dict[str, Any]:
    from registry_comparison import compare

    open_project({"path": params["project_path"]})
    return compare(params)


def comparison_detail(params: dict[str, Any]) -> dict[str, Any]:
    from registry_comparison import comparison_detail as detail

    open_project({"path": params["project_path"]})
    return detail(params)


def preview_transfer(params: dict[str, Any]) -> dict[str, Any]:
    from registry_transfer import preview_transfer as preview

    return preview(params)


def transfer_items(params: dict[str, Any]) -> dict[str, Any]:
    from registry_transfer import transfer_items as transfer

    return transfer(params)


def pending_transfers(params: dict[str, Any]) -> dict[str, Any]:
    from registry_transfer import pending_transfers as load

    return {"transfers": load(params["path"])}


def _new_lifecycle_file(params: dict[str, Any], *, release: bool) -> dict[str, Any]:
    from registry_lifecycle import create_training_release, fork_working_copy

    source = _path(params["path"])
    destination = _path(params["destination"])
    with closing(_connection(source)) as connection:
        _assert_expected_fingerprint(connection, params)
        fingerprint = dataset_fingerprint(connection)
    operation = create_training_release if release else fork_working_copy
    receipt = operation(
        source,
        destination,
        actor=params.get("actor"),
        reason=params.get("reason"),
        expected_fingerprint=fingerprint,
    )
    return {**receipt, **_open_info(destination)}


def fork_working_copy(params: dict[str, Any]) -> dict[str, Any]:
    return _new_lifecycle_file(params, release=False)


def create_training_release(params: dict[str, Any]) -> dict[str, Any]:
    return _new_lifecycle_file(params, release=True)


def _prepare_bound_items(
    connection: sqlite3.Connection, item_ids: list[str]
) -> dict[str, Any]:
    if not _has_pelagia_extension(connection):
        return {}
    from Pelagia.roi_archive_curation import prepare_pelagia_bound_item

    return {
        item_id: prepare_pelagia_bound_item(connection, item_id) for item_id in item_ids
    }


def _sync_bound_item(
    connection: sqlite3.Connection,
    prepared: dict[str, Any],
    item_id: str,
    action: str,
    actor: str | None,
    details: dict[str, Any],
) -> None:
    if item_id in prepared:
        from Pelagia.roi_archive_curation import synchronize_pelagia_bound_item

        synchronize_pelagia_bound_item(
            connection, prepared[item_id], action=action, actor=actor, details=details
        )


def _selected_item_ids(
    params: dict[str, Any], connection: sqlite3.Connection | None = None
) -> list[str]:
    if params.get("selection_token"):
        from registry_views import resolve_selection_snapshot

        if connection is None:
            raise ServiceError(
                "Selection snapshots require an open dataset transaction"
            )
        snapshot = resolve_selection_snapshot(
            connection, str(params["selection_token"]), require_current=True
        )
        if not snapshot["item_ids"]:
            raise ServiceError("The selected query contains no ROIs")
        return snapshot["item_ids"]
    ids = params.get("item_ids")
    if (
        not isinstance(ids, list)
        or not ids
        or any(not isinstance(value, str) or not value for value in ids)
    ):
        raise ServiceError("Select at least one item")
    return list(dict.fromkeys(ids))


def delete_rois(params: dict[str, Any]) -> dict[str, Any]:
    from registry_collection_export import assert_projectable
    from registry_collections import remove_deleted_roi_memberships
    from registry_history import checkpoint_before_write

    if not params.get("expected_fingerprint"):
        raise ServiceError("Refresh the dataset before deleting ROIs")
    path = _path(params["path"])
    actor = params.get("actor")
    with closing(_connection(path, writable=True, native_revision=True)) as connection:
        info = _assert_dataset_readable(connection)
        _assert_expected_fingerprint(connection, params)
        tables = assert_projectable(connection, operation="delete ROIs from",
                                    known_history=frozenset({"registry_transfer_receipts", "registry_geometry_revisions"}))
        ids = _selected_item_ids(params, connection)
        if params.get("expected_count") != len(ids):
            raise ServiceError("The selected ROI count changed. Confirm the new selection before deleting.")
        # Stage the selection once so large and frozen selections use the same transaction.
        connection.execute("CREATE TEMP TABLE registry_deleted_items(item_id TEXT PRIMARY KEY)")
        connection.executemany("INSERT INTO registry_deleted_items VALUES (?)", ((item_id,) for item_id in ids))
        matching = connection.execute("""SELECT count(*) FROM dataset_items i
            JOIN registry_deleted_items d USING(item_id) WHERE i.dataset_id=?""", (info["dataset_id"],)).fetchone()[0]
        if matching != len(ids):
            raise ServiceError("One or more selected ROIs are no longer in this dataset")
        if "registry_transfer_receipts" in tables and connection.execute("""SELECT 1
            FROM registry_transfer_receipts r JOIN json_each(r.id_map_json) mapped
            JOIN registry_deleted_items d ON d.item_id=mapped.value
            WHERE r.state='pending_source_removal' LIMIT 1""").fetchone():
            raise ServiceError("Complete the pending transfer before deleting its ROIs")

        point = checkpoint_before_write(path, name=f"Before deleting {len(ids)} {'ROI' if len(ids) == 1 else 'ROIs'}", actor=actor)
        scope = "item_id IN (SELECT item_id FROM registry_deleted_items)"
        asset_references = [("classification_items", "image_asset_id")]
        if info["dataset_type"] == "mask_refinement":
            asset_references = [("mask_refinement_items", "image_asset_id"),
                                ("mask_refinement_items", "candidate_mask_asset_id"), ("mask_annotations", "mask_asset_id")]
        array_references = [("model_evidence", field) for field in ("logits_array_id", "embedding_array_id", "output_array_id")]
        payloads = [("assets", "asset_id", asset_references), ("evidence_arrays", "array_id", array_references)]
        # Record only payloads owned by the selected ROIs. Shared payloads are retained below.
        for table, key, references in payloads:
            candidates = " UNION ".join(f"SELECT {column} FROM {relation} WHERE {scope} AND {column} IS NOT NULL"
                                        for relation, column in references)
            connection.execute(f"CREATE TEMP TABLE registry_removed_{table} AS SELECT {key} FROM {table} WHERE {key} IN ({candidates})")

        if "registry_collection_members" in tables:
            remove_deleted_roi_memberships(connection, actor=actor)
        if "registry_roi_flag_events" in tables:
            connection.execute(f"DELETE FROM registry_roi_flag_events WHERE {scope}")
        if "registry_selection_snapshot_items" in tables:
            connection.execute(f"""DELETE FROM registry_selection_snapshots WHERE selection_token IN
                (SELECT selection_token FROM registry_selection_snapshot_items WHERE {scope})""")
        try:
            connection.execute(f"DELETE FROM dataset_items WHERE {scope}")
            for table, key, references in payloads:
                remaining = " UNION ".join(f"SELECT {column} FROM {relation} WHERE {column} IS NOT NULL"
                                           for relation, column in references)
                connection.execute(f"""DELETE FROM {table} WHERE {key} IN (SELECT {key} FROM registry_removed_{table})
                    AND {key} NOT IN ({remaining})""")
            _event(connection, info, "pelagic_registry.rois_deleted", actor,
                   {"item_count": len(ids), "item_ids": ids, "checkpoint_id": point["checkpoint_id"]})
            remaining_count = connection.execute("SELECT count(*) FROM dataset_items WHERE dataset_id=?", (info["dataset_id"],)).fetchone()[0]
            connection.commit()
        except sqlite3.IntegrityError as exc:
            raise ServiceError("A surviving record depends on a selected ROI. The deletion was rolled back.") from exc
        return {"count": len(ids), "remaining_count": remaining_count, "checkpoint_id": point["checkpoint_id"]}


def set_roi_flag(params: dict[str, Any]) -> dict[str, Any]:
    from registry_flags import append_flags

    flagged = params.get("flagged")
    if not isinstance(flagged, bool):
        raise ServiceError("Flagged must be true or false")
    connection = _connection(_path(params["path"]), writable=True)
    try:
        _assert_expected_fingerprint(connection, params)
        item_ids = _selected_item_ids(params, connection)
        prepared = _prepare_bound_items(connection, item_ids)
        actor = params.get("actor")
        flag_ids = append_flags(
            connection,
            item_ids,
            flagged=flagged,
            actor=actor,
            notes=params.get("notes"),
        )
        for item_id, flag_id in zip(item_ids, flag_ids, strict=True):
            _sync_bound_item(
                connection, prepared, item_id, "flag", actor, {"flag_id": flag_id}
            )
        _event(
            connection,
            read_dataset_info(connection),
            "pelagic_registry.roi_flag_updated",
            actor,
            {
                "item_ids": item_ids,
                "flag_ids": flag_ids,
                "flagged": flagged,
            },
        )
        connection.commit()
        return {"flag_ids": flag_ids, "flagged": flagged}
    finally:
        connection.close()


def list_collections(params: dict[str, Any]) -> dict[str, Any]:
    from registry_collections import list_collections as read_collections

    with closing(_connection(_path(params["path"]))) as connection:
        return {"collections": read_collections(connection)}


def _collection_action(params: dict[str, Any], action: str) -> dict[str, Any]:
    from registry_collections import (
        add_members,
        archive_collection,
        create_collection,
        remove_members,
        transfer_members,
        undo_membership_event,
        update_collection,
    )

    actor = params.get("actor")
    collection_id = str(params.get("collection_id") or "")
    with closing(_connection(_path(params["path"]), writable=True)) as connection:
        _assert_expected_fingerprint(connection, params)
        if action == "create":
            result = create_collection(
                connection,
                name=params["name"],
                metadata=params.get("metadata"),
                actor=actor,
            )
        elif action == "update":
            result = update_collection(
                connection,
                collection_id,
                name=params.get("name"),
                metadata=params.get("metadata"),
                actor=actor,
            )
        elif action == "archive":
            result = archive_collection(
                connection,
                collection_id,
                archived=bool(params.get("archived", True)),
                actor=actor,
            )
        elif action == "add":
            result = add_members(
                connection,
                collection_id,
                _selected_item_ids(params, connection),
                actor=actor,
            )
        elif action == "remove":
            result = remove_members(
                connection,
                collection_id,
                _selected_item_ids(params, connection),
                actor=actor,
            )
        elif action == "transfer":
            result = transfer_members(
                connection,
                str(params["source_collection_id"]),
                str(params["destination_collection_id"]),
                _selected_item_ids(params, connection),
                mode=str(params.get("mode", "copy")),
                actor=actor,
            )
            result["event_id"] = result["destination_event_id"]
        else:
            result = undo_membership_event(
                connection, str(params["event_id"]), actor=actor
            )
        _event(
            connection,
            read_dataset_info(connection),
            f"pelagic_registry.collection_{action}",
            actor,
            result,
        )
        connection.commit()
        return result


def _collection_filter(
    connection: sqlite3.Connection, params: dict[str, Any]
) -> tuple[str, list[str]]:
    from registry_collections import list_collections as read_collections

    collection_id = params.get("collection_id")
    if not collection_id:
        return "", []
    if not any(
        row["collection_id"] == collection_id for row in read_collections(connection)
    ):
        raise ServiceError("Collection does not exist in this dataset")
    return (
        " AND EXISTS (SELECT 1 FROM registry_collection_members cm WHERE cm.item_id=i.item_id AND cm.collection_id=?)",
        [collection_id],
    )


def label_distribution(params: dict[str, Any]) -> dict[str, Any]:
    """Count current classification labels across the whole selected scope."""
    with closing(_connection(_path(params["path"]))) as connection:
        connection.execute("BEGIN")
        info = _assert_dataset_readable(connection)
        if info["dataset_type"] != "classification":
            return {"supported": False}
        where, values = _collection_filter(connection, params)
        counts = {
            row["label_id"]: (row["count"], row["candidates"])
            for row in connection.execute(
                f"""SELECT ann.label_id, count(*) AS count,
                           count(CASE WHEN ann.status='candidate' THEN 1 END) AS candidates
                    FROM dataset_items i
                    LEFT JOIN classification_annotations ann ON ann.item_id=i.item_id
                        AND ann.is_current=1 AND ann.status IN ('accepted','candidate')
                    WHERE i.dataset_id=? {where}
                    GROUP BY ann.label_id""",
                [info["dataset_id"], *values],
            )
        }
        labels = []
        for row in connection.execute(
            "SELECT label_id,name,parent_label_id FROM classification_labels WHERE dataset_id=? ORDER BY class_index,name",
            (info["dataset_id"],),
        ):
            count, candidates = counts.get(row["label_id"], (0, 0))
            labels.append({**dict(row), "count": count, "candidates": candidates})
        return {
            "supported": True,
            "total": sum(count for count, _ in counts.values()),
            "unlabeled": counts.get(None, (0, 0))[0],
            "labels": labels,
        }


def browse_items(params: dict[str, Any]) -> dict[str, Any]:
    from registry_evidence import evidence_rows, summarize
    from registry_flags import flag_states
    from registry_views import query_items

    path = _path(params["path"])
    limit = min(max(int(params.get("limit", 80)), 1), 500)
    offset = max(int(params.get("offset", 0)), 0)
    query = str(params.get("query") or "").strip().lower()
    connection = _connection(path)
    try:
        connection.execute("BEGIN")
        info = _assert_dataset_readable(connection)
        where, collection_values = _collection_filter(connection, params)
        filters = _requested_filters(params)
        model_run = filters.get("model_run")
        include_evidence = params.get("include_evidence") is True
        page_ids = None
        page_total = None
        query_offset = offset
        if "filters" in params or params.get("sort"):
            page = query_items(
                connection,
                filters=filters,
                sort=str(params.get("sort", "updated_desc")),
                limit=limit,
                offset=offset,
            )
            page_ids = [row["item_id"] for row in page["items"]]
            page_total = page["total"]
            if not page_ids:
                return {
                    "items": [],
                    "total": page_total,
                    "offset": offset,
                    "limit": limit,
                }
            slots = ",".join("?" for _ in page_ids)
            where += f" AND i.item_id IN ({slots})"
            collection_values.extend(page_ids)
            query = ""
            query_offset = 0
        if info["dataset_type"] == "mask_refinement":
            result = _browse_mask_items(
                connection, info, query, limit, query_offset, where, collection_values
            )
            if page_ids is not None:
                by_id = {row["item_id"]: row for row in result["items"]}
                result.update(
                    items=[by_id[item_id] for item_id in page_ids],
                    offset=offset,
                    total=page_total,
                )
            if include_evidence:
                evidence = evidence_rows(
                    connection, [row["item_id"] for row in result["items"]], model_run
                )
                for row in result["items"]:
                    row["evidence_summary"] = summarize(
                        evidence.get(row["item_id"], [])
                    )
            return result
        values: list[Any] = [info["dataset_id"], *collection_values]
        if query:
            where += " AND (lower(coalesce(i.source_key,'')) LIKE ? OR lower(coalesce(label.name,'')) LIKE ?)"
            values.extend([f"%{query}%", f"%{query}%"])
        rows = connection.execute(
            f"""SELECT i.item_id,i.source_key,i.metadata_json,a.content_sha256,a.media_type,a.encoding,a.shape_json,
            label.label_id,label.name AS label_name,ann.annotation_id,ann.status AS annotation_status,
            review.decision AS review_decision,
            coalesce((SELECT json_group_array(d.name) FROM item_descriptor_annotations da JOIN descriptor_definitions d ON d.descriptor_id=da.descriptor_id WHERE da.item_id=i.item_id AND da.is_current=1 AND da.status='accepted' AND d.scope='target'),'[]') AS target_descriptors,
            coalesce((SELECT json_group_array(d.name) FROM item_descriptor_annotations da JOIN descriptor_definitions d ON d.descriptor_id=da.descriptor_id WHERE da.item_id=i.item_id AND da.is_current=1 AND da.status='accepted' AND d.scope='image'),'[]') AS image_descriptors
            FROM dataset_items i JOIN classification_items ci ON ci.item_id=i.item_id JOIN assets a ON a.asset_id=ci.image_asset_id
            LEFT JOIN classification_annotations ann ON ann.item_id=i.item_id AND ann.is_current=1
            LEFT JOIN classification_labels label ON label.label_id=ann.label_id
            LEFT JOIN classification_annotation_reviews review ON review.review_id=(SELECT r.review_id FROM classification_annotation_reviews r WHERE r.annotation_id=ann.annotation_id ORDER BY r.created_at DESC,r.review_id DESC LIMIT 1)
            WHERE i.dataset_id=? {where} ORDER BY i.created_at,i.item_id LIMIT ? OFFSET ?""",
            [*values, limit, query_offset],
        ).fetchall()
        total = (
            page_total
            if page_total is not None
            else connection.execute(
                f"""SELECT count(*) FROM dataset_items i LEFT JOIN classification_annotations ann ON ann.item_id=i.item_id AND ann.is_current=1 LEFT JOIN classification_labels label ON label.label_id=ann.label_id WHERE i.dataset_id=? {where}""",
                values,
            ).fetchone()[0]
        )
        if page_ids is not None:
            by_id = {row["item_id"]: row for row in rows}
            rows = [by_id[item_id] for item_id in page_ids]
        ids = [row["item_id"] for row in rows]
        flags = flag_states(connection, ids)
        evidence = evidence_rows(connection, ids, model_run) if include_evidence else {}
        frozen: set[str] = set()
        if ids and params.get("selection_token"):
            slots = ",".join("?" for _ in ids)
            frozen = {
                row[0]
                for row in connection.execute(
                    f"""SELECT item_id FROM registry_selection_snapshot_items
                WHERE selection_token=? AND item_id IN ({slots})""",
                    [params["selection_token"], *ids],
                )
            }
    finally:
        connection.close()
    return {
        "items": [
            {
                **_item_row(row),
                "flagged": flags.get(row["item_id"], False),
                "frozen": row["item_id"] in frozen,
                "evidence_summary": summarize(evidence.get(row["item_id"], []))
                if include_evidence
                else None,
            }
            for row in rows
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


def _browse_mask_items(
    connection: sqlite3.Connection,
    info: dict[str, Any],
    query: str,
    limit: int,
    offset: int,
    where: str = "",
    collection_values: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    values: list[Any] = [info["dataset_id"], *collection_values]
    if query:
        where += " AND lower(coalesce(i.source_key,'')) LIKE ?"
        values.append(f"%{query}%")
    rows = connection.execute(
        f"""SELECT i.item_id,i.source_key,i.metadata_json,a.content_sha256,a.media_type,a.encoding,a.shape_json,
        NULL AS label_id,NULL AS label_name,NULL AS annotation_id,NULL AS annotation_status,NULL AS review_decision,
        '[]' AS target_descriptors,'[]' AS image_descriptors,
        CASE WHEN mi.candidate_mask_asset_id IS NULL THEN 0 ELSE 1 END AS candidate_mask_available,
        CASE WHEN ann.annotation_id IS NULL THEN 0 ELSE 1 END AS accepted_mask_available,
        ann.status AS mask_status
        FROM dataset_items i JOIN mask_refinement_items mi ON mi.item_id=i.item_id JOIN assets a ON a.asset_id=mi.image_asset_id
        LEFT JOIN mask_annotations ann ON ann.item_id=i.item_id AND ann.is_current=1
        WHERE i.dataset_id=? {where} ORDER BY i.created_at,i.item_id LIMIT ? OFFSET ?""",
        [*values, limit, offset],
    ).fetchall()
    total = connection.execute(
        f"SELECT count(*) FROM dataset_items i WHERE i.dataset_id=? {where}", values
    ).fetchone()[0]
    return {
        "items": [_item_row(row) for row in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


def _mask_item_detail(connection: sqlite3.Connection, item_id: str) -> dict[str, Any]:
    row = connection.execute(
        """SELECT i.*,a.asset_id,CASE WHEN length(a.payload)<=33554432 THEN a.payload END AS payload,a.encoding,a.media_type,a.shape_json,a.dtype,a.original_filename,
        NULL AS annotation_id,NULL AS label_id,NULL AS annotation_created_at,NULL AS annotator,NULL AS source,NULL AS confidence,NULL AS status,NULL AS notes,NULL AS label_name,
        '[]' AS target_descriptors,'[]' AS image_descriptors,
        mi.candidate_mask_asset_id,ann.annotation_id AS mask_annotation_id,ann.mask_asset_id,ann.created_at AS mask_created_at,ann.annotator AS mask_annotator,ann.method AS mask_method,ann.status AS mask_status,ann.notes AS mask_notes
        FROM dataset_items i JOIN mask_refinement_items mi ON mi.item_id=i.item_id JOIN assets a ON a.asset_id=mi.image_asset_id
        LEFT JOIN mask_annotations ann ON ann.item_id=i.item_id AND ann.is_current=1 WHERE i.item_id=?""",
        (item_id,),
    ).fetchone()
    if row is None:
        raise ServiceError("Dataset item was not found")
    history = connection.execute(
        "SELECT annotation_id,created_at,annotator,method,status,notes,mask_asset_id,parent_annotation_id FROM mask_annotations WHERE item_id=? ORDER BY created_at DESC,annotation_id DESC",
        (item_id,),
    ).fetchall()
    preview = _preview_data_url(
        row["payload"], row["encoding"], row["shape_json"], row["dtype"]
    )
    result = _item_row(row)
    result.pop("payload", None)
    result["preview_data_url"] = preview
    result["history"] = [_row(entry) for entry in history]
    result["candidate_mask_available"] = row["candidate_mask_asset_id"] is not None
    result["accepted_mask_available"] = row["mask_annotation_id"] is not None
    return result


def _item_model_evidence(
    connection: sqlite3.Connection, item_id: str
) -> list[dict[str, Any]]:
    from registry_evidence import evidence_rows

    return evidence_rows(connection, [item_id]).get(item_id, [])


def list_evidence_runs(params: dict[str, Any]) -> dict[str, Any]:
    with closing(_connection(_path(params["path"]))) as connection:
        return {
            "runs": [
                dict(row)
                for row in connection.execute("""
                SELECT inference_run_id,name,model_artifact_id,created_at,status
                FROM inference_runs r WHERE EXISTS (
                    SELECT 1 FROM model_evidence e WHERE e.inference_run_id=r.inference_run_id
                ) ORDER BY created_at DESC,inference_run_id
            """)
            ]
        }


def _geometry_state(connection: sqlite3.Connection, item_id: str) -> dict[str, Any]:
    row = connection.execute(
        "SELECT * FROM item_geometry WHERE item_id=?", (item_id,)
    ).fetchone()
    result: dict[str, Any] = {"geometry": dict(row) if row else None}
    if connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='registry_geometry_revisions'"
    ).fetchone():
        result["geometry_history"] = [
            dict(entry, action="Geometry revision")
            for entry in connection.execute(
                """SELECT * FROM registry_geometry_revisions
                WHERE source_item_id=? OR derived_item_id=? ORDER BY created_at DESC""",
                (item_id, item_id),
            )
        ]
    return result


def mask_workspace(params: dict[str, Any]) -> dict[str, Any]:
    from registry_mask_edit import aligned_asset_preview, image_dimensions, mask_state

    with closing(_connection(_path(params["path"]))) as connection:
        connection.execute("BEGIN")
        info = _assert_dataset_readable(connection)
        result = mask_state(connection, str(params["item_id"]))
        width, height = image_dimensions(result["image"]["shape_json"])
        image = aligned_asset_preview(
            connection, result["image"]["asset_id"], width, height
        )
        truth = aligned_asset_preview(
            connection,
            (result["current_truth"] or {}).get("asset_id"),
            width,
            height,
            mask=True,
        )
        candidate = aligned_asset_preview(
            connection,
            (result["candidate"] or {}).get("asset_id"),
            width,
            height,
            mask=True,
        )
        return {
            **result,
            "width": width,
            "height": height,
            "image_data_url": image,
            "truth_data_url": truth,
            "candidate_data_url": candidate,
            "editable": bool(image and (not result["current_truth"] or truth))
            and info["lifecycle"] == "working"
            and not _has_pelagia_extension(connection),
            "edit_fingerprint": _edit_fingerprint(
                connection, dataset_fingerprint(connection)
            ),
        }


def save_truth_mask(params: dict[str, Any]) -> dict[str, Any]:
    from registry_mask_edit import write_accepted_truth_mask

    if not params.get("expected_fingerprint"):
        raise ServiceError("Open the mask workspace before saving a revision")
    with closing(
        _connection(_path(params["path"]), writable=True, native_revision=True)
    ) as connection:
        _assert_expected_fingerprint(connection, params)
        item_id = str(params["item_id"])
        actor = str(params.get("actor") or "")
        result = write_accepted_truth_mask(
            connection,
            item_id,
            params["truth_png_base64"],
            coordinate_grid=params["coordinate_grid"],
            actor=actor,
            notes=params.get("notes"),
        )
        _event(
            connection,
            read_dataset_info(connection),
            "pelagic_registry.truth_mask",
            actor,
            {"item_id": item_id, **result},
        )
        connection.commit()
        return result


def item_detail(params: dict[str, Any]) -> dict[str, Any]:
    from registry_flags import flag_history

    path = _path(params["path"])
    item_id = str(params["item_id"])
    connection = _connection(path)
    try:
        info = _assert_dataset_readable(connection)
        if info["dataset_type"] == "mask_refinement":
            result = _mask_item_detail(connection, item_id)
            result["model_evidence"] = _item_model_evidence(connection, item_id)
            return {**result, **_geometry_state(connection, item_id)}
        row = connection.execute(
            """SELECT i.*,a.asset_id,CASE WHEN length(a.payload)<=33554432 THEN a.payload END AS payload,a.encoding,a.media_type,a.shape_json,a.dtype,a.original_filename,
             ann.annotation_id,ann.label_id,ann.created_at AS annotation_created_at,ann.annotator,ann.source,ann.confidence,ann.status,ann.notes,
             label.name AS label_name,
             coalesce((SELECT json_group_array(d.name) FROM item_descriptor_annotations da JOIN descriptor_definitions d ON d.descriptor_id=da.descriptor_id WHERE da.item_id=i.item_id AND da.is_current=1 AND da.status='accepted' AND d.scope='target'),'[]') AS target_descriptors,
             coalesce((SELECT json_group_array(d.name) FROM item_descriptor_annotations da JOIN descriptor_definitions d ON d.descriptor_id=da.descriptor_id WHERE da.item_id=i.item_id AND da.is_current=1 AND da.status='accepted' AND d.scope='image'),'[]') AS image_descriptors
             FROM dataset_items i JOIN classification_items ci ON ci.item_id=i.item_id JOIN assets a ON a.asset_id=ci.image_asset_id
             LEFT JOIN classification_annotations ann ON ann.item_id=i.item_id AND ann.is_current=1 LEFT JOIN classification_labels label ON label.label_id=ann.label_id WHERE i.item_id=?""",
            (item_id,),
        ).fetchone()
        if row is None:
            raise ServiceError("Dataset item was not found")
        history = connection.execute(
            """SELECT ann.annotation_id,ann.created_at,ann.annotator,ann.source,ann.status,ann.notes,label.name AS label_name,
             (SELECT r.decision FROM classification_annotation_reviews r WHERE r.annotation_id=ann.annotation_id ORDER BY r.created_at DESC,r.review_id DESC LIMIT 1) review_decision
             FROM classification_annotations ann JOIN classification_labels label ON label.label_id=ann.label_id WHERE ann.item_id=? ORDER BY ann.created_at DESC,ann.annotation_id DESC""",
            (item_id,),
        ).fetchall()
        preview = _preview_data_url(
            row["payload"], row["encoding"], row["shape_json"], row["dtype"]
        )
        result = _item_row(row)
        result.pop("payload", None)
        result["preview_data_url"] = preview
        result["history"] = [_row(entry) for entry in history]
        flags = flag_history(connection, item_id)
        result["flag_history"] = flags
        result["flagged"] = bool(flags and flags[-1]["flagged"])
        result["review_history"] = [
            dict(entry)
            for entry in connection.execute(
                """SELECT r.*
            FROM classification_annotation_reviews r
            JOIN classification_annotations a ON a.annotation_id=r.annotation_id
            WHERE a.item_id=? ORDER BY julianday(r.created_at) DESC,r.review_id DESC""",
                (item_id,),
            )
        ]
        result["model_evidence"] = _item_model_evidence(connection, item_id)
        return {**result, **_geometry_state(connection, item_id)}
    finally:
        connection.close()


def item_preview(params: dict[str, Any]) -> dict[str, Any]:
    """Return one bounded preview, requested only for visible gallery tiles."""
    path = _path(params["path"])
    item_id = str(params["item_id"])
    max_edge = min(max(int(params.get("max_edge", 240)), 48), 768)
    connection = _connection(path)
    try:
        info = _assert_dataset_readable(connection)
        item_table = (
            "mask_refinement_items"
            if info["dataset_type"] == "mask_refinement"
            else "classification_items"
        )
        row = connection.execute(
            f"""SELECT a.asset_id, CASE WHEN length(a.payload)<=33554432 THEN a.payload END AS payload,a.encoding,a.shape_json,a.dtype
            FROM {item_table} ci JOIN assets a ON a.asset_id=ci.image_asset_id WHERE ci.item_id=?""",
            (item_id,),
        ).fetchone()
        if row is None:
            raise ServiceError("Dataset item was not found")
        if params.get("intrinsic") is True:
            from registry_mask_edit import (
                MaskEditError,
                aligned_asset_preview,
                image_dimensions,
            )

            try:
                width, height = image_dimensions(row["shape_json"])
                intrinsic = aligned_asset_preview(
                    connection, row["asset_id"], width, height
                )
            except MaskEditError:
                intrinsic = None
            return {"item_id": item_id, "preview_data_url": intrinsic}
        preview = _preview_data_url(
            row["payload"],
            row["encoding"],
            row["shape_json"],
            row["dtype"],
            max_edge=max_edge,
        )
        return {"item_id": item_id, "preview_data_url": preview}
    finally:
        connection.close()


def assign_classification(params: dict[str, Any]) -> dict[str, Any]:
    path = _path(params["path"])
    label_id = str(params["label_id"])
    actor = params.get("actor")
    connection = _connection(path, writable=True)
    try:
        _assert_expected_fingerprint(connection, params)
        item_ids = _selected_item_ids(params, connection)
        info = read_dataset_info(connection)
        if (
            connection.execute(
                "SELECT 1 FROM classification_labels WHERE label_id=? AND dataset_id=?",
                (label_id, info["dataset_id"]),
            ).fetchone()
            is None
        ):
            raise ServiceError("Classification label was not found")
        existing = {
            row[0]
            for row in connection.execute(
                "SELECT item_id FROM classification_items WHERE item_id IN (%s)"
                % ",".join("?" * len(item_ids)),
                item_ids,
            )
        }
        if existing != set(item_ids):
            raise ServiceError("One or more selected items are unavailable")
        prepared = _prepare_bound_items(connection, item_ids)
        annotation_ids = []
        changes = []
        can_undo = True
        for item_id in item_ids:
            prior = connection.execute(
                "SELECT annotation_id FROM classification_annotations WHERE item_id=? AND is_current=1",
                (item_id,),
            ).fetchone()
            can_undo = can_undo and prior is not None
            if prior:
                connection.execute(
                    "UPDATE classification_annotations SET is_current=0 WHERE annotation_id=?",
                    (prior[0],),
                )
            annotation_id = str(uuid.uuid4())
            annotation_ids.append(annotation_id)
            changes.append({
                "item_id": item_id, "before": prior[0] if prior else None,
                "after": annotation_id,
            })
            connection.execute(
                """INSERT INTO classification_annotations(annotation_id,item_id,label_id,created_at,annotator,source,confidence,status,is_current,parent_annotation_id,notes,metadata_json)
                VALUES(?,?,?,?,?,'manual',NULL,'accepted',1,?,?,'{}')""",
                (
                    annotation_id,
                    item_id,
                    label_id,
                    utc_now(),
                    actor,
                    prior[0] if prior else None,
                    params.get("notes"),
                ),
            )
            _sync_bound_item(
                connection,
                prepared,
                item_id,
                "classification",
                actor,
                {"annotation_id": annotation_id},
            )
        _event(
            connection,
            info,
            "pelagic_registry.classification_assigned",
            actor,
            {
                "item_ids": item_ids,
                "label_id": label_id,
                "annotation_ids": annotation_ids,
            },
        )
        fingerprint = _edit_fingerprint(connection, dataset_fingerprint(connection))
        connection.commit()
    finally:
        connection.close()
    return {
        "annotation_ids": annotation_ids,
        "count": len(annotation_ids),
        "can_undo": can_undo,
        "changes": changes,
        "edit_fingerprint": fingerprint,
    }


def restore_classifications(params: dict[str, Any]) -> dict[str, Any]:
    """Restore exact classification revisions while preserving annotation and review history."""
    path = _path(params["path"])
    targets = params.get("targets")
    actor = params.get("actor")
    direction = params.get("direction")
    if direction not in ("undo", "redo", "restore") or not isinstance(targets, list) or not targets:
        raise ServiceError("Choose a classification revision to restore")
    if not params.get("expected_fingerprint"):
        raise ServiceError("Classification history requires the current dataset fingerprint")
    with closing(_connection(path, writable=True)) as connection:
        _assert_expected_fingerprint(connection, params)
        info = read_dataset_info(connection)
        revisions = {}
        for target in targets:
            if not isinstance(target, dict) or not isinstance(target.get("item_id"), str) or "annotation_id" not in target:
                raise ServiceError("Invalid classification history target")
            item_id, annotation_id = target["item_id"], target["annotation_id"]
            if item_id in revisions or not connection.execute(
                "SELECT 1 FROM classification_items WHERE item_id=?", (item_id,),
            ).fetchone():
                raise ServiceError("Invalid ROI for classification history")
            if annotation_id is not None and (
                not isinstance(annotation_id, str) or not connection.execute(
                    "SELECT 1 FROM classification_annotations WHERE item_id=? AND annotation_id=?",
                    (item_id, annotation_id),
                ).fetchone()
            ):
                raise ServiceError("Classification revision is unavailable for this ROI")
            revisions[item_id] = annotation_id
        prepared = _prepare_bound_items(connection, list(revisions))
        for item_id, annotation_id in revisions.items():
            connection.execute(
                "UPDATE classification_annotations SET is_current=0 WHERE item_id=? AND is_current=1", (item_id,),
            )
            if annotation_id is not None:
                connection.execute(
                    "UPDATE classification_annotations SET is_current=1 WHERE annotation_id=?", (annotation_id,),
                )
            _sync_bound_item(connection, prepared, item_id, "classification", actor, {"annotation_id": annotation_id})
        event_type = "classification_restored" if direction == "restore" else f"classification_{direction}"
        _event(connection, info, f"pelagic_registry.{event_type}", actor, {"targets": targets})
        fingerprint = _edit_fingerprint(connection, dataset_fingerprint(connection))
        connection.commit()
    return {"count": len(revisions), "edit_fingerprint": fingerprint}


def review_classification(params: dict[str, Any]) -> dict[str, Any]:
    path = _path(params["path"])
    actor = str(params["reviewer"]).strip()
    annotation_ids = list(
        dict.fromkeys(str(value) for value in params.get("annotation_ids", []))
    )
    if not actor:
        raise ServiceError("Reviewer is required")
    connection = _connection(path, writable=True)
    try:
        _assert_expected_fingerprint(connection, params)
        if params.get("selection_token") or "item_ids" in params:
            selected = _selected_item_ids(params, connection)
            slots = ",".join("?" for _ in selected)
            annotation_ids = [
                row[0]
                for row in connection.execute(
                    f"SELECT annotation_id FROM classification_annotations WHERE is_current=1 AND item_id IN ({slots})",
                    selected,
                )
            ]
            if len(annotation_ids) != len(selected):
                raise ServiceError(
                    "Every selected ROI needs a current classification before review"
                )
        if not annotation_ids:
            raise ServiceError("Select at least one annotation")
        info = read_dataset_info(connection)
        annotations = {}
        for annotation_id in annotation_ids:
            annotation = connection.execute(
                "SELECT item_id,status,is_current FROM classification_annotations WHERE annotation_id=?",
                (annotation_id,),
            ).fetchone()
            if annotation is None:
                raise ServiceError("Annotation was not found")
            if not annotation["is_current"]:
                raise ServiceError(
                    "The selected annotation is no longer current. Refresh and retry the review"
                )
            if params["decision"] == "verified" and annotation["status"] != "accepted":
                raise ServiceError(
                    "Accept the current classification before verifying it"
                )
            annotations[annotation_id] = annotation["item_id"]
        prepared = _prepare_bound_items(connection, list(annotations.values()))
        review_ids = []
        for annotation_id, item_id in annotations.items():
            review_id = add_classification_annotation_review(
                connection,
                annotation_id,
                actor,
                str(params["decision"]),
                notes=params.get("notes"),
            )
            review_ids.append(review_id)
            _sync_bound_item(
                connection, prepared, item_id, "review", actor, {"review_id": review_id}
            )
        _event(
            connection,
            info,
            "pelagic_registry.classification_reviewed",
            actor,
            {
                "annotation_ids": annotation_ids,
                "review_ids": review_ids,
                "decision": params["decision"],
            },
        )
        connection.commit()
    finally:
        connection.close()
    return {"review_ids": review_ids}


def undo_classification(params: dict[str, Any]) -> dict[str, Any]:
    """Append compensating revisions for an entire still-current label edit."""
    path = _path(params["path"])
    ids = params.get("annotation_ids", [params.get("annotation_id")])
    if (
        not isinstance(ids, list)
        or not ids
        or any(not isinstance(value, str) or not value for value in ids)
    ):
        raise ServiceError("Choose at least one annotation to undo")
    annotation_ids = list(dict.fromkeys(ids))
    actor = params.get("actor")
    with closing(_connection(path, writable=True)) as connection:
        _assert_expected_fingerprint(connection, params)
        info = read_dataset_info(connection)
        revisions = []
        for annotation_id in annotation_ids:
            current = connection.execute(
                """SELECT a.item_id,a.parent_annotation_id,p.label_id,p.status
                FROM classification_annotations a
                LEFT JOIN classification_annotations p
                  ON p.annotation_id=a.parent_annotation_id AND p.item_id=a.item_id
                WHERE a.annotation_id=? AND a.is_current=1""",
                (annotation_id,),
            ).fetchone()
            if current is None:
                raise ServiceError("Only the current annotation can be undone")
            if current["parent_annotation_id"] is None:
                raise ServiceError(
                    "The initial annotation has no prior classification to restore"
                )
            if current["label_id"] is None:
                raise ServiceError("The prior annotation is unavailable")
            revisions.append(current)
        prepared = _prepare_bound_items(
            connection, [row["item_id"] for row in revisions]
        )
        restored_ids = []
        for annotation_id, prior in zip(annotation_ids, revisions, strict=True):
            item_id = prior["item_id"]
            connection.execute(
                "UPDATE classification_annotations SET is_current=0 WHERE annotation_id=?",
                (annotation_id,),
            )
            restored_id = str(uuid.uuid4())
            connection.execute(
                """INSERT INTO classification_annotations(annotation_id,item_id,label_id,created_at,annotator,source,confidence,status,is_current,parent_annotation_id,notes,metadata_json)
                VALUES(?,?,?,?,?,'undo',NULL,?,1,?,?,'{}')""",
                (
                    restored_id,
                    item_id,
                    prior["label_id"],
                    utc_now(),
                    actor,
                    prior["status"],
                    annotation_id,
                    params.get("notes"),
                ),
            )
            restored_ids.append(restored_id)
            _sync_bound_item(
                connection,
                prepared,
                item_id,
                "classification",
                actor,
                {"annotation_id": restored_id},
            )
            _event(
                connection,
                info,
                "pelagic_registry.classification_undone",
                actor,
                {
                    "undone_annotation_id": annotation_id,
                    "restored_annotation_id": restored_id,
                },
            )
        connection.commit()
    return {"annotation_id": restored_ids[0], "annotation_ids": restored_ids}


def list_descriptors(params: dict[str, Any]) -> dict[str, Any]:
    path = _path(params["path"])
    connection = _connection(path)
    try:
        info = _assert_dataset_readable(connection)
        rows = connection.execute(
            "SELECT descriptor_id,scope,name,parent_descriptor_id,concept_id,concept_type,selectable,exclusive_within_parent,preferred,metadata_json,created_at,deprecated_at FROM descriptor_definitions WHERE dataset_id=? ORDER BY scope,name",
            (info["dataset_id"],),
        ).fetchall()
        return {"descriptors": [_row(row) for row in rows]}
    finally:
        connection.close()


def assign_descriptor(params: dict[str, Any]) -> dict[str, Any]:
    path = _path(params["path"])
    scope = str(params["scope"]).lower().removesuffix("_tags")
    descriptor_id = params.get("descriptor_id")
    if scope not in {"target", "image"}:
        raise ServiceError("Descriptor scope must be target or image")
    connection = _connection(path, writable=True)
    try:
        _assert_expected_fingerprint(connection, params)
        item_ids = _selected_item_ids(params, connection)
        info = read_dataset_info(connection)
        prepared = _prepare_bound_items(connection, item_ids)
        if descriptor_id is None:
            name = str(params.get("name") or "").strip()
            if not name:
                raise ServiceError("Provide a descriptor ID or a descriptor name")
            existing = connection.execute(
                "SELECT descriptor_id FROM descriptor_definitions WHERE dataset_id=? AND scope=? AND name=?",
                (info["dataset_id"], scope, name),
            ).fetchone()
            descriptor_id = (
                existing["descriptor_id"]
                if existing
                else add_descriptor_definition(connection, name, scope)
            )
        descriptor = connection.execute(
            "SELECT descriptor_id FROM descriptor_definitions WHERE descriptor_id=? AND dataset_id=? AND scope=? AND deprecated_at IS NULL",
            (descriptor_id, info["dataset_id"], scope),
        ).fetchone()
        if descriptor is None:
            raise ServiceError("Descriptor was not found in the requested scope")
        results = [
            add_item_descriptor_annotation(
                connection,
                item_id,
                str(descriptor_id),
                assigned=bool(params.get("assigned", True)),
                annotator=params.get("actor"),
                notes=params.get("notes"),
            )
            for item_id in item_ids
        ]
        for item_id, annotation_id in zip(item_ids, results, strict=True):
            _sync_bound_item(
                connection,
                prepared,
                item_id,
                "descriptor",
                params.get("actor"),
                {"annotation_id": annotation_id},
            )
        _event(
            connection,
            info,
            "pelagic_registry.descriptor_assigned",
            params.get("actor"),
            {
                "item_ids": item_ids,
                "descriptor_id": descriptor_id,
                "assigned": bool(params.get("assigned", True)),
                "annotation_ids": results,
            },
        )
        connection.commit()
    finally:
        connection.close()
    return {"descriptor_id": descriptor_id, "annotation_ids": results}


def list_labels(params: dict[str, Any]) -> dict[str, Any]:
    connection = _connection(_path(params["path"]))
    try:
        info = _assert_dataset_readable(connection)
        if info["dataset_type"] != "classification":
            return {"labels": []}
        rows = connection.execute(
            "SELECT label_id,class_index,name,parent_label_id,metadata_json FROM classification_labels WHERE dataset_id=? ORDER BY class_index,name",
            (info["dataset_id"],),
        ).fetchall()
        return {"labels": [_row(row) for row in rows]}
    finally:
        connection.close()


@lru_cache(maxsize=1)
def _core_vocabulary() -> dict[str, Any]:
    # Share the catalog file without importing Pelagia's server services in the desktop runtime.
    resource = resources.files("Pelagia").joinpath("assets", CORE_TAXONOMY_FILENAME)
    content = tomllib.loads(resource.read_text(encoding="utf-8"))
    catalog = content["vocabulary"]
    return {**content, "catalog_key": f"{catalog['id']}@{catalog['version']}"}


def list_core_vocabulary(params: dict[str, Any]) -> dict[str, Any]:
    """Expose the pinned Pelagia taxonomy without mutating a dataset."""
    del params
    vocabulary = _core_vocabulary()
    return {
        "catalog_key": vocabulary["catalog_key"],
        "filename": CORE_TAXONOMY_FILENAME,
        "vocabulary": vocabulary["vocabulary"],
        "taxonomy": vocabulary["taxonomy"],
        "target_tags": vocabulary["target_tags"],
        "image_tags": vocabulary["image_tags"],
    }


def _ensure_core_concept(
    connection: sqlite3.Connection, node_id: str, actor: str | None
) -> str:
    core = _core_vocabulary()
    nodes = core["taxonomy"]["nodes"]
    concept = next((node for node in nodes if node["id"] == node_id), None)
    if concept is None or not concept.get("selectable", True):
        raise ServiceError(
            "Pelagia Core taxonomy concept is unavailable for label mapping"
        )
    catalog = core["vocabulary"]
    vocabulary_id = catalog["id"]
    concept_id = taxonomy_concept_id(vocabulary_id, node_id)
    current = connection.execute(
        "SELECT vocabulary_id,vocabulary_version,vocabulary_node_id,selectable FROM taxonomy_concepts WHERE concept_id=?",
        (concept_id,),
    ).fetchone()
    if current is not None:
        if tuple(current) != (vocabulary_id, catalog["version"], node_id, 1):
            raise ServiceError(
                "The dataset's Pelagia Core concept differs from the bundled revision"
            )
        return concept_id

    if connection.execute(
        "SELECT 1 FROM taxonomy_concepts WHERE vocabulary_id=? LIMIT 1",
        (vocabulary_id,),
    ).fetchone():
        raise ServiceError(
            "The dataset has a different or partial Pelagia Core catalog"
        )
    for node in nodes:
        for mapping in node.get("mappings", ()):
            existing = connection.execute(
                "SELECT 1 FROM taxonomy_concept_mappings WHERE authority=? AND scheme=? AND identifier=?",
                (mapping["authority"], mapping["scheme"], str(mapping["identifier"])),
            ).fetchone()
            if existing is not None:
                raise ServiceError(
                    "Pelagia Core would replace an existing dataset taxonomy mapping"
                )
    resource = resources.files("Pelagia").joinpath("assets", CORE_TAXONOMY_FILENAME)
    with resources.as_file(resource) as taxonomy_path:
        import_taxonomy_concepts(connection, taxonomy_path, actor=actor)
    return concept_id


def create_label(params: dict[str, Any]) -> dict[str, Any]:
    """Create one editable classification label and optionally pin it to Pelagia Core."""
    path = _path(params["path"])
    name = str(params.get("name") or "").strip()
    if not name:
        raise ServiceError("A label name is required")
    metadata = params.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise ServiceError("Label metadata must be an object")
    relationship = str(params.get("relationship") or "exact")
    if relationship not in {"exact", "broader", "narrower", "related"}:
        raise ServiceError("relationship must be exact, broader, narrower, or related")
    connection = _connection(path, writable=True)
    try:
        _assert_expected_fingerprint(connection, params)
        info = read_dataset_info(connection)
        duplicate = connection.execute(
            "SELECT label_id,name FROM classification_labels WHERE dataset_id=? AND lower(name)=lower(?)",
            (info["dataset_id"], name),
        ).fetchone()
        if duplicate is not None:
            raise ServiceError(
                f"Classification label already exists: {duplicate['name']!r}"
            )
        next_index = int(
            connection.execute(
                "SELECT coalesce(max(class_index), -1) + 1 FROM classification_labels WHERE dataset_id=?",
                (info["dataset_id"],),
            ).fetchone()[0]
        )
        label_id = str(uuid.uuid4())
        connection.execute(
            """INSERT INTO classification_labels(label_id,dataset_id,class_index,name,parent_label_id,metadata_json)
            VALUES(?,?,?,?,NULL,?)""",
            (
                label_id,
                info["dataset_id"],
                next_index,
                name,
                json.dumps(metadata, sort_keys=True),
            ),
        )
        mapping: dict[str, Any] | None = None
        concept_node_id = params.get("concept_node_id")
        if concept_node_id is not None:
            concept_id = _ensure_core_concept(
                connection, str(concept_node_id), params.get("actor")
            )
            mapping = map_classification_label_to_concept(
                connection,
                name,
                concept_id,
                relationship=relationship,
                mapped_by=params.get("actor"),
            )
        _event(
            connection,
            info,
            "pelagic_registry.classification_label_created",
            params.get("actor"),
            {
                "label_id": label_id,
                "class_index": next_index,
                "name": name,
                "concept_node_id": concept_node_id,
            },
        )
        connection.commit()
    finally:
        connection.close()
    return {
        "label": {
            "label_id": label_id,
            "class_index": next_index,
            "name": name,
            "parent_label_id": None,
            "metadata_json": metadata,
        },
        "mapping": mapping,
    }


def metadata_history(params: dict[str, Any]) -> dict[str, Any]:
    from registry_metadata_edit import editor_toml

    connection = _connection(_path(params["path"]))
    try:
        info = _assert_dataset_readable(connection)
        documents = connection.execute(
            "SELECT name,source_filename,source_format,parsed_json,raw_text,sha256,created_at FROM metadata_documents WHERE dataset_id=? ORDER BY name",
            (info["dataset_id"],),
        ).fetchall()
        events = connection.execute(
            "SELECT event_id,event_type,created_at,actor,details_json FROM dataset_events WHERE dataset_id=? ORDER BY created_at DESC,event_id DESC LIMIT 500",
            (info["dataset_id"],),
        ).fetchall()
        revisions = []
        if connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='registry_document_revisions' AND type='table'"
        ).fetchone():
            revisions = connection.execute(
                "SELECT * FROM registry_document_revisions ORDER BY rowid DESC LIMIT 500"
            ).fetchall()
        return {
            "dataset": info,
            "editor_toml": editor_toml(info),
            "documents": [_row(row) for row in documents],
            "events": [_row(row) for row in events],
            "document_revisions": [_row(row) for row in revisions],
        }
    finally:
        connection.close()


def update_metadata(params: dict[str, Any]) -> dict[str, Any]:
    """Update documented dataset fields without changing unknown metadata or documents."""
    path = _path(params["path"])
    allowed = {"name", "title", "description", "version"}
    changes = {
        key: value for key, value in params.get("dataset", {}).items() if key in allowed
    }
    from registry_documents import update_dataset_details

    is_toml = "metadata_toml" in params
    if is_toml:
        from registry_metadata_edit import parse_editor_toml

        parsed = parse_editor_toml(params["metadata_toml"])
        changes, details = parsed["dataset"], parsed["details"]
    else:
        details = params.get("details") or {}
    if not isinstance(details, dict):
        raise ServiceError("Dataset details must be an object")
    if not changes and not details:
        raise ServiceError("Supply at least one supported dataset metadata field")
    if not str(changes.get("name", "existing")).strip():
        raise ServiceError("Dataset name cannot be empty")
    connection = _connection(path, writable=True)
    try:
        _assert_expected_fingerprint(connection, params)
        info = read_dataset_info(connection)
        previous = {key: info.get(key) for key in changes}
        if changes:
            assignments = ", ".join(f"{key}=?" for key in changes)
            connection.execute(
                f"UPDATE dataset SET {assignments}, updated_at=? WHERE singleton=1",
                [*changes.values(), utc_now()],
            )
        structured = (
            update_dataset_details(connection, details, allow_extensions=is_toml)
            if details
            else {}
        )
        _event(
            connection,
            info,
            "pelagic_registry.metadata_updated",
            params.get("actor"),
            {"before": previous, "after": changes, "details": structured},
        )
        connection.commit()
    finally:
        connection.close()
    return metadata_history({"path": str(path)})


def preview_metadata(params: dict[str, Any]) -> dict[str, Any]:
    from registry_metadata_edit import parse_editor_toml

    return parse_editor_toml(params["metadata_toml"])


def attach_metadata_document(params: dict[str, Any]) -> dict[str, Any]:
    from registry_documents import attach_document

    path = _path(params["path"])
    with closing(_connection(path, writable=True)) as connection:
        _assert_expected_fingerprint(connection, params)
        result = attach_document(
            connection,
            _path(params["document_path"]),
            name=params.get("name"),
            actor=params.get("actor"),
        )
        if result["changed"]:
            _event(
                connection,
                read_dataset_info(connection),
                "pelagic_registry.metadata_document_revised",
                params.get("actor"),
                result,
            )
        connection.commit()
    return metadata_history({"path": str(path)})


def _import_destination(params: dict[str, Any], project_root: Path, dataset_id: str) -> Path:
    if params.get("destination"):
        return _path(params["destination"])
    datasets_directory = project_root / "datasets"
    datasets_directory.mkdir(exist_ok=True)
    return datasets_directory / f"{dataset_id}.sqlite"


def import_dataset(params: dict[str, Any]) -> dict[str, Any]:
    """Add a compatible database to a project as a managed copy or read-only reference."""
    project_root = _path(params["project_path"])
    project = open_project({"path": str(project_root)})
    source = _path(params["source_path"])
    source_info = _open_info(source)
    managed = bool(params.get("managed", True))
    if managed:
        destination = _import_destination(params, project_root, source_info["dataset_id"])
        if destination.exists():
            raise ServiceError("This managed dataset already exists in the project")
        exported = export_preservation(
            {"path": str(source), "destination": str(destination)}
        )
        dataset_path = _catalog_path(destination, project_root)
        try:
            source_info = prepare_dataset({"path": exported["path"], "actor": params.get("actor")})
        except Exception:
            destination.unlink(missing_ok=True)
            raise
    else:
        dataset_path = str(source)
    project["datasets"] = [
        entry
        for entry in project.get("datasets", [])
        if entry.get("dataset_id") != source_info["dataset_id"]
    ]
    project["datasets"].append(
        _catalog_entry(source_info, dataset_path, managed=managed)
    )
    try:
        _save_project(project_root, project)
    except Exception:
        if managed:
            destination.unlink(missing_ok=True)
        raise
    return {
        "project": open_project({"path": str(project_root)}),
        "dataset": source_info,
    }


def export_preservation(params: dict[str, Any]) -> dict[str, Any]:
    source = _path(params["path"])
    destination = _path(params["destination"])
    if (
        params.get("collection_id")
        or params.get("selection_token")
        or "item_ids" in params
    ):
        from registry_collection_export import export_collection_subset

        with closing(_connection(source)) as connection:
            _assert_expected_fingerprint(connection, params)
            expected = dataset_fingerprint(connection)
        export_collection_subset(
            source,
            destination,
            collection_id=params.get("collection_id")
            if not params.get("selection_token")
            else None,
            selection_token=params.get("selection_token"),
            explicit_item_ids=_selected_item_ids(params)
            if "item_ids" in params
            else None,
            expected_fingerprint=expected,
        )
        return _open_info(destination)
    if source == destination or destination.exists():
        raise ServiceError("Export destination must be a new path")
    source_connection = _connection(source)
    try:
        source_connection.execute("BEGIN")
        _assert_expected_fingerprint(source_connection, params)
        report = validate_database(source_connection)
        if not report["valid"]:
            raise ServiceError(
                "Dataset does not satisfy the Oracle Builder V1 contract: "
                + "; ".join(report["errors"])
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
        )
        os.close(file_descriptor)
        temporary = Path(temporary_name)
        try:
            with closing(sqlite3.connect(temporary)) as target:
                source_connection.backup(target)
            with closing(sqlite3.connect(temporary)) as target:
                report = validate_database(target)
            if not report["valid"]:
                raise ServiceError(
                    "Staged export is invalid: " + "; ".join(report["errors"])
                )
            os.link(temporary, destination)
        finally:
            if temporary.exists():
                temporary.unlink()
    finally:
        source_connection.close()
    return _open_info(destination)


def dataset_history(params: dict[str, Any]) -> dict[str, Any]:
    from registry_history import available, list_checkpoints

    path = _path(params["path"])
    offset = max(0, int(params.get("offset", 0)))
    with closing(_connection(path)) as connection:
        connection.execute("BEGIN")
        info = _assert_dataset_readable(connection)
        events = connection.execute(
            """SELECT event_id,event_type,created_at,actor,details_json
               FROM dataset_events WHERE dataset_id=? ORDER BY rowid DESC LIMIT 101 OFFSET ?""",
            (info["dataset_id"], offset),
        ).fetchall()
        return {
            "events": [_row(event) for event in events[:100]],
            "has_more": len(events) > 100,
            "checkpoints": list_checkpoints(path, info["dataset_id"]) if offset == 0 else [],
            "checkpoint_available": available() and info["lifecycle"] == "working",
        }


def create_dataset_checkpoint(params: dict[str, Any]) -> dict[str, Any]:
    from registry_history import checkpoint

    path = _path(params["path"])
    name = str(params.get("name") or "").strip()
    if not name or len(name) > 120:
        raise ServiceError("Enter a checkpoint name of up to 120 characters.")
    with closing(_connection(path)) as connection:
        connection.execute("BEGIN")
        if _assert_dataset_readable(connection)["lifecycle"] != "working":
            raise ServiceError("Checkpoints require a working dataset.")
        _assert_expected_fingerprint(connection, params)
        return checkpoint(path, connection, name=name, actor=params.get("actor"))


def restore_dataset_checkpoint(params: dict[str, Any]) -> dict[str, Any]:
    from registry_history import checkpoint_source

    path = _path(params["path"])
    destination = _path(params["destination"])
    identifier = str(params["checkpoint_id"])
    with closing(_connection(path)) as connection:
        dataset_id = _assert_dataset_readable(connection)["dataset_id"]
    snapshot = checkpoint_source(path, dataset_id, identifier)

    def build(temporary: Path) -> None:
        with closing(_connection(snapshot)) as source, closing(sqlite3.connect(temporary)) as target:
            source.backup(target)
            target.row_factory = sqlite3.Row
            info = read_dataset_info(target)
            if info["dataset_id"] != dataset_id or info["lifecycle"] != "working":
                raise ServiceError("The checkpoint does not contain the expected working dataset.")
            _event(target, info, "pelagic_registry.checkpoint_restored", params.get("actor"), {
                "checkpoint_id": identifier,
            })
            target.commit()

    _build_and_publish(destination, build)
    return _open_info(destination)


def _assert_dataset_readable(connection: sqlite3.Connection) -> dict[str, Any]:
    try:
        info = read_dataset_info(connection)
    except (DatasetSchemaError, sqlite3.Error) as exc:
        raise ServiceError(
            f"Dataset does not satisfy the Oracle Builder V1 contract: {exc}"
        ) from exc
    if (
        info["schema_name"] != "oracle_builder_dataset"
        or info["schema_version"] != "1.5.0"
    ):
        raise ServiceError("Unsupported Oracle Builder dataset schema")
    return info


def _assert_expected_fingerprint(
    connection: sqlite3.Connection, params: dict[str, Any]
) -> None:
    expected = params.get("expected_fingerprint")
    if expected is not None:
        if str(expected) != _edit_fingerprint(
            connection, dataset_fingerprint(connection)
        ):
            raise ServiceError(
                "Dataset changed since it was opened. Refresh and retry the edit"
            )


def _preview_data_url(
    payload: bytes | None,
    encoding: str | None,
    shape: object,
    dtype: str | None,
    *,
    max_edge: int = 768,
) -> str | None:
    """Load optional display codecs only for an actual preview request."""
    try:
        from roi_preview import preview_data_url
    except ImportError:
        return None
    return preview_data_url(payload, encoding, shape, dtype, max_edge=max_edge)


def _item_row(row: sqlite3.Row) -> dict[str, Any]:
    result = _row(row)
    for key in ("target_descriptors", "image_descriptors"):
        value = result.get(key)
        if isinstance(value, str):
            try:
                result[key] = json.loads(value)
            except json.JSONDecodeError:
                result[key] = []
    return result


def _row(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    for key, value in list(result.items()):
        if key.endswith("_json") and isinstance(value, str):
            try:
                result[key] = json.loads(value)
            except json.JSONDecodeError:
                pass
    return result


def import_preferences(params: dict[str, Any]) -> dict[str, Any]:
    from registry_preferences import read_preferences

    return read_preferences(_path(params["path"]))


def export_preferences(params: dict[str, Any]) -> dict[str, Any]:
    from registry_preferences import write_preferences

    destination = _path(params["destination"])
    write_preferences(destination, params["settings"])
    return {"path": str(destination)}


METHODS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "import_preferences": import_preferences,
    "export_preferences": export_preferences,
    "create_project": create_project,
    "open_project": open_project,
    "create_dataset": create_dataset,
    "preview_folder_import": preview_folder_import,
    "import_folder": import_folder,
    "preview_images_import": preview_images_import,
    "import_images": import_images,
    "inspect_dataset": inspect_dataset,
    "prepare_dataset": prepare_dataset,
    "list_saved_views": saved_views,
    "save_view": save_view,
    "freeze_selection": freeze_selection,
    "compare": compare_datasets,
    "comparison_detail": comparison_detail,
    "preview_transfer": preview_transfer,
    "transfer_items": transfer_items,
    "pending_transfers": pending_transfers,
    "browse_items": browse_items,
    "list_evidence_runs": list_evidence_runs,
    "item_detail": item_detail,
    "item_preview": item_preview,
    "mask_workspace": mask_workspace,
    "save_truth_mask": save_truth_mask,
    "list_labels": list_labels,
    "list_core_vocabulary": list_core_vocabulary,
    "list_collections": list_collections,
    "create_collection": partial(_collection_action, action="create"),
    "create_collection_file": create_collection_file,
    "update_collection": partial(_collection_action, action="update"),
    "archive_collection": partial(_collection_action, action="archive"),
    "add_collection_members": partial(_collection_action, action="add"),
    "remove_collection_members": partial(_collection_action, action="remove"),
    "transfer_collection_members": partial(_collection_action, action="transfer"),
    "undo_collection_operation": partial(_collection_action, action="undo"),
    "create_label": create_label,
    "assign_classification": assign_classification,
    "review_classification": review_classification,
    "undo_classification": undo_classification,
    "restore_classifications": restore_classifications,
    "select_matching_items": select_matching_items,
    "list_descriptors": list_descriptors,
    "assign_descriptor": assign_descriptor,
    "set_roi_flag": set_roi_flag,
    "metadata_history": metadata_history,
    "label_distribution": label_distribution,
    "delete_rois": delete_rois,
    "preview_metadata": preview_metadata,
    "update_metadata": update_metadata,
    "attach_metadata_document": attach_metadata_document,
    "import_dataset": import_dataset,
    "export_preservation": export_preservation,
    "dataset_history": dataset_history,
    "create_dataset_checkpoint": create_dataset_checkpoint,
    "restore_dataset_checkpoint": restore_dataset_checkpoint,
    "fork_working_copy": fork_working_copy,
    "create_training_release": create_training_release,
}

HISTORY_EDIT_METHODS = frozenset({
    "create_collection", "update_collection", "archive_collection", "add_collection_members",
    "remove_collection_members", "transfer_collection_members", "undo_collection_operation",
    "create_label", "assign_classification", "review_classification", "undo_classification",
    "restore_classifications", "assign_descriptor", "set_roi_flag", "update_metadata",
    "attach_metadata_document", "save_truth_mask", "transfer_items", "delete_rois",
})


def dispatch(request: dict[str, Any]) -> dict[str, Any]:
    from registry_history import capture_session

    method = request.get("method")
    params = request.get("params", {})
    if method not in METHODS:
        raise ServiceError(f"Unknown method {method!r}")
    if not isinstance(params, dict):
        raise ServiceError("params must be an object")
    session_id = params.get("history_session")
    if not session_id or method not in HISTORY_EDIT_METHODS:
        return METHODS[method](params)
    token = capture_session.set((str(session_id), params.get("actor") or params.get("reviewer")))
    try:
        return METHODS[method](params)
    finally:
        capture_session.reset(token)


def main() -> None:
    for line in sys.stdin:
        try:
            request = json.loads(line)
            result = {"result": dispatch(request)}
        except (
            ServiceError,
            DatasetSchemaError,
            sqlite3.Error,
            OSError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            result = {"error": str(exc)}
        print(json.dumps(result, default=str), flush=True)


if __name__ == "__main__":
    main()
