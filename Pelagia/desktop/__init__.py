"""Desktop runtime supervision for the Pelagia Server application.

The supervisor is intentionally separate from the Tauri process.  A desktop
window may exit while this process continues to own the local API and workers.
"""

from .runtime import DesktopRuntimeError, RuntimeConfig, RuntimeSupervisor

__all__ = ["DesktopRuntimeError", "RuntimeConfig", "RuntimeSupervisor"]
