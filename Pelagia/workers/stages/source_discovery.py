"""Raw source discovery runs on the host that can read the import roots."""

from typing import Any

from ...services.context import AppContext
from ...services.import_discovery import scan_import_queue


def handle(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    if context.repository is None:
        raise RuntimeError("Source discovery requires a PostgreSQL repository.")
    return scan_import_queue(context.config.file_browser, job["payload"]["entries"], context.repository.import_io_slot)
