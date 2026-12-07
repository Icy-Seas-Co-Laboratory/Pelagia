from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import HTTPException, Request

from ..auth import require_project_read


def is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def configured_import_roots(request: Request) -> list[Path]:
    browser = request.app.state.context.config.file_browser
    roots = [browser.root_path_import_dir, *browser.allowed_root_paths]
    resolved: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        path = Path(root).expanduser().resolve()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        resolved.append(path)
    return resolved


def registry_upload_paths(request: Request) -> tuple[Path, Path]:
    roots = configured_import_roots(request)
    if not roots:
        raise HTTPException(503, "No import root is configured for uploaded datasets.")
    auth = require_project_read(request)
    assert auth.project_id is not None
    upload_root = (roots[0] / "registry-uploads").resolve()
    scope = hashlib.sha256(f"{auth.project_id}\x00{auth.username}".encode()).hexdigest()
    return upload_root, upload_root / scope


def _protect_registry_upload_namespace(
    request: Request,
    *,
    presented: Path,
    resolved: Path,
    roots: list[Path],
) -> None:
    if not roots:
        return
    namespace = roots[0] / "registry-uploads"
    canonical_namespace = namespace.resolve()
    presented_in_namespace = presented == namespace or is_relative_to(presented, namespace)
    resolved_in_namespace = (
        resolved == canonical_namespace or is_relative_to(resolved, canonical_namespace)
    )
    if not presented_in_namespace and not resolved_in_namespace:
        return
    if resolved_in_namespace and not presented_in_namespace:
        raise HTTPException(
            403, "Uploaded datasets must use their directly issued server path."
        )
    # The namespace root itself is visible so Registry can present a filtered
    # directory listing without revealing another scope's contents.
    if resolved == canonical_namespace:
        return

    _, own_uploads = registry_upload_paths(request)
    presented_own = namespace / own_uploads.name
    resolved_own = canonical_namespace / own_uploads.name
    # Paths presented through the private upload namespace must remain there
    # after canonicalization. This rejects traversal and symlink escapes, while
    # an ordinary configured-root alias to an owned upload remains usable.
    if presented_in_namespace:
        relative = presented.relative_to(namespace)
        expected_resolved = canonical_namespace / relative
        if (
            ".." in relative.parts
            or not is_relative_to(presented, presented_own)
            or not is_relative_to(resolved, resolved_own)
            or resolved != expected_resolved
        ):
            raise HTTPException(
                403, "Uploaded datasets belong to another Registry user or project."
            )


def resolve_allowed_import_path(request: Request, source_path: str) -> Path:
    presented = Path(source_path).expanduser()
    if not presented.is_absolute():
        presented = Path.cwd() / presented
    resolved = presented.resolve()
    roots = configured_import_roots(request)
    if roots and not any(resolved == root or is_relative_to(resolved, root) for root in roots):
        raise HTTPException(
            status_code=403,
            detail="Source path is outside the configured import roots.",
        )
    _protect_registry_upload_namespace(
        request, presented=presented, resolved=resolved, roots=roots
    )
    return resolved
