"""Scan configured server source paths without opening media or registering assets."""

from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from itertools import count
from math import ceil
from os import walk
from pathlib import Path
from typing import Any, ContextManager

from ..config import FileBrowserConfig
from ..domain import AssetKind
from ..processing.ingest import is_interchange_dataset, is_supported_image_file, is_supported_video_file

MAX_DISCOVERED_SOURCES = 10_000
MAX_DISCOVERY_DIRECTORIES = 100_000
_MAX_WARNINGS_PER_PATH = 50
_MAX_SCAN_CHUNK_SIZE = 16
ResolvePath = Callable[[Path], Path]


class DiscoveryError(ValueError):
    """A selected population cannot be scanned within the discovery contract."""


class DiscoveryReadError(DiscoveryError):
    """A selected tree could not be read completely."""


@dataclass(frozen=True)
class DiscoveredSource:
    source_path: str
    kind: str
    filename: str


def _is_visible_source(path: Path, root: Path) -> bool:
    return path.is_relative_to(root) and not any(part.startswith(".") for part in path.relative_to(root).parts)


def configured_roots(config: FileBrowserConfig) -> list[Path]:
    return list(dict.fromkeys(
        Path(root).expanduser().resolve()
        for root in (config.root_path_import_dir, *config.allowed_root_paths)
    ))


def resolve_raw_source(
    path: Path, roots: list[Path], upload_namespace: Path, canonical_namespace: Path,
) -> Path:
    """Raw imports share configured media roots, excluding private Registry uploads."""
    presented = path.expanduser().absolute()
    resolved = presented.resolve()
    if (
        not any(resolved.is_relative_to(root) for root in roots)
        or presented.is_relative_to(upload_namespace)
        or resolved.is_relative_to(canonical_namespace)
    ):
        raise PermissionError("Path is outside the configured raw import locations.")
    return resolved


def selected_paths(resolve: ResolvePath, roots: list[Path], paths: list[str], *, recursive: bool) -> tuple[list[Path], list[str]]:
    """Resolve, deduplicate, and discard selections covered by another folder."""
    selected = sorted({resolve(Path(value)) for value in paths}, key=lambda path: (len(path.parts), str(path)))
    if any(not any(_is_visible_source(path, root) for root in roots) for path in selected):
        raise PermissionError("Selected paths must be inside visible import roots.")
    result: list[Path] = []
    warnings: list[str] = []
    for path in selected:
        covering_parent = next(
            (
                parent for parent in result
                if parent.is_dir()
                and path.is_relative_to(parent)
                and (recursive or (path.is_file() and path.parent == parent))
            ),
            None,
        )
        if covering_parent is not None:
            warnings.append(f"Covered selection will be imported through folder {covering_parent.name}: {path.name}")
            continue
        result.append(path)
    return result, warnings


def discover_sources(
    resolve: ResolvePath, roots: list[Path], selected: list[Path], recursive: bool,
    directory_budget: Iterator[int],
    on_subdirectories: Callable[[list[Path]], None] | None = None,
) -> tuple[list[DiscoveredSource], list[str]]:
    """Bounded discovery deliberately does not interpret interchange packages as frames."""
    sources: dict[tuple[str, str], DiscoveredSource] = {}
    warnings: list[str] = []
    omitted_warnings = 0

    def warn(message: str) -> None:
        nonlocal omitted_warnings
        if len(warnings) < _MAX_WARNINGS_PER_PATH:
            warnings.append(message)
        else:
            omitted_warnings += 1

    def allowed_path(path: Path) -> Path | None:
        try:
            return resolve(path)
        except (OSError, RuntimeError):
            return None

    def visible_path(path: Path) -> Path | None:
        resolved = allowed_path(path)
        if resolved is not None and any(_is_visible_source(resolved, root) for root in roots):
            return resolved
        return None

    def add(path: Path, kind: str) -> None:
        resolved = visible_path(path)
        if resolved is None:
            warn(f"Skipped source outside the configured import roots: {path}")
            return
        if len(sources) >= MAX_DISCOVERED_SOURCES and (str(resolved), kind) not in sources:
            raise DiscoveryError(f"Discovery exceeds the {MAX_DISCOVERED_SOURCES} source limit; narrow the selection.")
        key = (str(resolved), kind)
        sources[key] = DiscoveredSource(source_path=str(resolved), kind=kind, filename=resolved.name)

    def on_walk_error(error: OSError) -> None:
        name = Path(error.filename).name if error.filename else "directory"
        raise DiscoveryReadError(
            f"Discovery could not read selected directory {name!r}; check its permissions and retry.",
        ) from error

    for selected_path in selected:
        if not selected_path.exists():
            warn(f"Skipped missing selected path: {selected_path}")
            continue
        if selected_path.is_file():
            if is_supported_image_file(selected_path):
                add(selected_path, AssetKind.IMAGE.value)
            elif is_supported_video_file(selected_path):
                add(selected_path, AssetKind.VIDEO.value)
            else:
                warn(f"Unsupported selected file type: {selected_path.name}")
            continue
        if not selected_path.is_dir():
            warn(f"Unsupported selected path: {selected_path}")
            continue
        if is_interchange_dataset(selected_path):
            warn(f"Skipped unsupported Pelagia interchange package: {selected_path}")
            continue
        for current, directory_names, file_names in walk(
            selected_path, topdown=True, followlinks=False, onerror=on_walk_error,
        ):
            if next(directory_budget) > MAX_DISCOVERY_DIRECTORIES:
                raise DiscoveryError(f"Discovery exceeds the {MAX_DISCOVERY_DIRECTORIES} directory limit; narrow the selection.")
            folder = Path(current)
            if visible_path(folder) != folder:
                directory_names.clear()
                warn(f"Skipped directory whose resolved path changed during discovery: {folder}")
                continue
            # Prune hidden directories, all directory symlinks, and packages before descent.
            kept_directories: list[str] = []
            for name in sorted(directory_names, key=str.casefold):
                child = folder / name
                if name.startswith("."):
                    continue
                if child.is_symlink():
                    warn(f"Skipped symlinked directory: {child}")
                    continue
                if visible_path(child) is None:
                    warn(f"Skipped directory outside the configured import roots: {child}")
                    continue
                if is_interchange_dataset(child):
                    warn(f"Skipped unsupported Pelagia interchange package: {child}")
                    continue
                kept_directories.append(name)
            if on_subdirectories is not None:
                on_subdirectories([folder / name for name in kept_directories])
            directory_names[:] = kept_directories if recursive else []

            image_files: list[Path] = []
            unsafe_image_frame = False
            for name in sorted(file_names, key=str.casefold):
                child = folder / name
                if name.startswith("."):
                    if not is_supported_image_file(child):
                        continue
                    if allowed_path(child) is None:
                        warn(f"Skipped hidden image frame outside the configured import roots: {child.name}")
                        unsafe_image_frame = True
                        continue
                    image_files.append(child)
                    warn(f"Sequence includes hidden image frame under the legacy whole-directory policy: {child.name}")
                    continue
                if child.is_symlink() and visible_path(child) is None:
                    warn(f"Skipped symlinked file outside the configured import roots: {child}")
                    unsafe_image_frame = unsafe_image_frame or is_supported_image_file(child)
                    continue
                if visible_path(child) is None:
                    warn(f"Skipped file outside the configured import roots: {child}")
                    unsafe_image_frame = unsafe_image_frame or is_supported_image_file(child)
                    continue
                if is_supported_image_file(child):
                    image_files.append(child)
                elif is_supported_video_file(child):
                    add(child, AssetKind.VIDEO.value)
            if image_files and not unsafe_image_frame:
                # A sequence must not later dereference an escaped frame symlink.
                if all(allowed_path(image) is not None for image in image_files):
                    add(folder, AssetKind.IMAGE_SEQUENCE.value)
    if omitted_warnings:
        warnings.append(f"{omitted_warnings} additional discovery warnings omitted.")
    return sorted(sources.values(), key=lambda source: (source.kind, source.source_path.casefold())), warnings


@dataclass(frozen=True)
class _ScanTask:
    index: int
    path: Path
    recursive: bool
    selected: bool = False


@dataclass
class _ScanResult:
    task: _ScanTask
    sources: list[DiscoveredSource]
    warnings: list[str]
    children: list[Path]
    unreadable: bool = False


def scan_import_queue(
    config: FileBrowserConfig, entries: list[dict[str, Any]],
    io_slot: Callable[[], ContextManager[bool]],
) -> dict[str, Any]:
    """Scan queued paths and their subdirectories with bounded global I/O."""
    roots = configured_roots(config)
    namespace = roots[0] / "registry-uploads"
    canonical_namespace = namespace.resolve()
    visible_roots = [root for root in roots if root.is_dir()]
    directory_budget = count(1)
    source_count = 0
    sources_by_group: list[dict[tuple[str, str], DiscoveredSource]] = [{} for _ in entries]
    warnings_by_group: list[list[str]] = [[] for _ in entries]
    failed: dict[int, str] = {}

    def resolve(path: Path) -> Path:
        return resolve_raw_source(path, roots, namespace, canonical_namespace)

    def scan(task: _ScanTask) -> _ScanResult:
        try:
            path = resolve(task.path)
        except (OSError, RuntimeError):
            return _ScanResult(task, [], [
                f"Queued path {task.index + 1} is unavailable or outside the configured raw import locations."
                if task.selected else f"Skipped unavailable directory: {task.path}",
            ], [])
        path_changed = not task.selected and (path != task.path or not path.is_dir())
        if path_changed or not any(_is_visible_source(path, root) for root in visible_roots):
            return _ScanResult(task, [], [
                f"Skipped path outside the visible import locations or changed during discovery: {task.path}",
            ], [])
        children: list[Path] = []
        try:
            sources, warnings = discover_sources(
                resolve, visible_roots, [path], False, directory_budget,
                on_subdirectories=children.extend if task.recursive else None,
            )
        except DiscoveryReadError as exc:
            return _ScanResult(task, [], [str(exc)], [], unreadable=True)
        return _ScanResult(task, sources, warnings, children)

    def scan_chunk(tasks: list[_ScanTask]) -> list[_ScanResult]:
        # A permit covers several shallow scans to avoid opening a database
        # session for every directory. Return child tasks to the shared queue.
        with io_slot():
            return [scan(task) for task in tasks]

    pending = deque(
        _ScanTask(index, Path(entry["source_path"]), entry["recursive"], selected=True)
        for index, entry in enumerate(entries)
    )
    workers = config.import_io_workers
    with ThreadPoolExecutor(max_workers=workers) as executor:
        active = set()
        while pending or active:
            while pending and len(active) < workers:
                available_workers = workers - len(active)
                chunk_size = min(_MAX_SCAN_CHUNK_SIZE, ceil(len(pending) / available_workers))
                tasks = [pending.popleft() for _ in range(chunk_size)]
                tasks = [task for task in tasks if task.index not in failed]
                if tasks:
                    active.add(executor.submit(scan_chunk, tasks))
            if not active:
                break
            completed, active = wait(active, return_when=FIRST_COMPLETED)
            for future in completed:
                for result in future.result():
                    index = result.task.index
                    if result.unreadable:
                        reason = result.warnings[0]
                        failed[index] = min(failed.get(index, reason), reason)
                    if index in failed:
                        continue
                    sources = sources_by_group[index]
                    for source in result.sources:
                        key = (source.kind, source.source_path)
                        if key not in sources:
                            source_count += 1
                            sources[key] = source
                    if source_count > MAX_DISCOVERED_SOURCES:
                        raise DiscoveryError(f"Discovery exceeds the {MAX_DISCOVERED_SOURCES} source limit; narrow the queue.")
                    warnings = warnings_by_group[index]
                    if len(warnings) <= _MAX_WARNINGS_PER_PATH:
                        remaining = _MAX_WARNINGS_PER_PATH - len(warnings)
                        warnings.extend(result.warnings[:remaining])
                        if len(result.warnings) > remaining:
                            warnings.append("Additional discovery warnings omitted.")
                    pending.extend(_ScanTask(index, child, True) for child in result.children)

    groups = []
    for index, sources in enumerate(sources_by_group):
        groups.append({
            "index": index,
            "sources": [] if index in failed else [
                asdict(source) for source in sorted(
                    sources.values(), key=lambda source: (source.kind, source.source_path.casefold(), source.source_path),
                )
            ],
            "warnings": [failed[index]] if index in failed else sorted(warnings_by_group[index]),
        })
    return {"groups": groups}
