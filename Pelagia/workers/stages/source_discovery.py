"""Raw source discovery runs on the host that can read the import roots."""

from typing import Any

from ...services.context import AppContext
from ...services.import_discovery import scan_import_queue


def handle(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    return scan_import_queue(context.config.file_browser, job["payload"]["entries"])
