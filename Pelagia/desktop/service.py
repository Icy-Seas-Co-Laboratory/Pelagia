"""Install a user-scoped OS service for the fixed Pelagia runtime supervisor."""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import plistlib
import shlex
import subprocess
import sys
import xml.etree.ElementTree as xml
from pathlib import Path

from .runtime import DesktopRuntimeError, RuntimeConfig, RuntimeSupervisor


def _label(value: str) -> str:
    if not value or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_" for character in value):
        raise DesktopRuntimeError("service label may contain only letters, digits, dot, dash, and underscore")
    return value


def _paths(label: str) -> tuple[Path, Path]:
    if sys.platform == "darwin":
        directory = Path.home() / "Library" / "LaunchAgents"
        return directory, directory / f"{label}.plist"
    if os.name == "nt":
        directory = Path.home() / "AppData" / "Local" / "Pelagia" / "services"
        return directory, directory / f"{label}.xml"
    directory = Path.home() / ".config" / "systemd" / "user"
    return directory, directory / f"{label}.service"


def _is_owned_definition(path: Path) -> bool:
    try:
        contents = path.read_bytes()
    except OSError:
        return False
    for encoding in ("utf-8", "utf-16"):
        try:
            text = contents.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "PelagiaDesktopRuntime" in text or "Managed-By: Pelagia.desktop" in text:
            return True
    return False


def _configuration_id(config: RuntimeConfig) -> str:
    return hashlib.sha256(str(config.source_path).encode()).hexdigest()


def _matches_configuration(path: Path, config: RuntimeConfig) -> bool:
    data = path.read_bytes()
    return any(_configuration_id(config) in data.decode(encoding, errors="ignore") for encoding in ("utf-8", "utf-16"))


def _windows_sid() -> str:
    result = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], check=True, capture_output=True, text=True, timeout=10)
    rows = list(csv.reader([result.stdout.strip()]))
    sid = rows[0][-1] if rows else ""
    if not sid.startswith("S-1-") or any(character not in "S-0123456789" for character in sid):
        raise DesktopRuntimeError("could not identify the current Windows user")
    return sid


def _windows_registered_task(config: RuntimeConfig, label: str) -> str | None:
    """Return an exact owned root task name, or None when it is absent."""

    expected_name = f"\\{label}"
    query_options = {"check": True, "capture_output": True, "text": True, "timeout": 15}
    try:
        result = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"], **query_options)
        rows = [row for row in csv.reader(result.stdout.splitlines()) if row]
        if any(len(row) < 3 or not row[0].startswith("\\") for row in rows):
            raise DesktopRuntimeError("could not safely interpret the registered Windows task list")
        matches = [row[0] for row in rows if row and row[0].casefold() == expected_name.casefold()]
        if len(matches) > 1:
            raise DesktopRuntimeError("multiple registered Windows tasks match the Pelagia service label")
        if not matches:
            return None
        task_name = matches[0]
        exported = subprocess.run(
            ["schtasks", "/Query", "/TN", task_name, "/XML"],
            check=True,
            capture_output=True,
            timeout=15,
        )
        root = xml.fromstring(exported.stdout)
    except DesktopRuntimeError:
        raise
    except (OSError, subprocess.SubprocessError, csv.Error, xml.ParseError) as exc:
        raise DesktopRuntimeError("could not safely inspect the registered Windows task") from exc
    descriptions = [
        element.text or ""
        for element in root.iter()
        if element.tag.rsplit("}", 1)[-1] == "Description"
    ]
    expected_description = f"PelagiaDesktopRuntime {_configuration_id(config)}"
    if descriptions != [expected_description]:
        raise DesktopRuntimeError("registered Windows task is not owned by this Pelagia configuration")
    return task_name


def render(config: RuntimeConfig, label: str) -> Path:
    directory, destination = _paths(label)
    directory.mkdir(parents=True, exist_ok=True)
    (config.state_directory / "logs").mkdir(parents=True, exist_ok=True)
    if destination.exists() and not _is_owned_definition(destination):
        raise DesktopRuntimeError(f"refusing to replace non-Pelagia service definition: {destination}")
    if destination.exists() and not _matches_configuration(destination, config):
        raise DesktopRuntimeError("service definition belongs to another configuration; remove it using its original configuration first")
    configuration_id = _configuration_id(config)
    command = [str(config.python), "-m", "Pelagia.desktop", "--config", str(config.source_path), "serve"]
    if sys.platform == "darwin":
        payload = {"Label": label, "PelagiaDesktopRuntime": True, "PelagiaConfigurationId": configuration_id, "ProgramArguments": command, "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "ProcessType": "Background", "StandardOutPath": str(config.state_directory / "logs" / "service.log"), "StandardErrorPath": str(config.state_directory / "logs" / "service.log")}
        destination.write_bytes(plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True))
    elif os.name == "nt":
        windowless_python = config.python.with_name("pythonw.exe")
        if config.python.name.lower() in {"python.exe", "python3.exe"} and windowless_python.is_file():
            command[0] = str(windowless_python)
        task = xml.Element("Task", {"version": "1.4", "xmlns": "http://schemas.microsoft.com/windows/2004/02/mit/task"})
        registration = xml.SubElement(task, "RegistrationInfo"); xml.SubElement(registration, "Description").text = f"PelagiaDesktopRuntime {configuration_id}"
        sid = _windows_sid()
        triggers = xml.SubElement(task, "Triggers"); trigger = xml.SubElement(triggers, "LogonTrigger"); xml.SubElement(trigger, "UserId").text = sid
        principals = xml.SubElement(task, "Principals"); principal = xml.SubElement(principals, "Principal", {"id": "Author"}); xml.SubElement(principal, "UserId").text = sid; xml.SubElement(principal, "LogonType").text = "InteractiveToken"; xml.SubElement(principal, "RunLevel").text = "LeastPrivilege"
        settings = xml.SubElement(task, "Settings"); xml.SubElement(settings, "MultipleInstancesPolicy").text = "IgnoreNew"; xml.SubElement(settings, "DisallowStartIfOnBatteries").text = "false"; xml.SubElement(settings, "StopIfGoingOnBatteries").text = "false"; xml.SubElement(settings, "StartWhenAvailable").text = "true"; xml.SubElement(settings, "ExecutionTimeLimit").text = "PT0S"
        restart = xml.SubElement(settings, "RestartOnFailure"); xml.SubElement(restart, "Interval").text = "PT1M"; xml.SubElement(restart, "Count").text = "8"
        actions = xml.SubElement(task, "Actions", {"Context": "Author"}); action = xml.SubElement(actions, "Exec"); xml.SubElement(action, "Command").text = command[0]; xml.SubElement(action, "Arguments").text = subprocess.list2cmdline(command[1:])
        xml.ElementTree(task).write(destination, encoding="utf-16", xml_declaration=True)
    else:
        unit = "\n".join(("# Managed-By: Pelagia.desktop", f"# Configuration-Id: {configuration_id}", "[Unit]", "Description=Pelagia desktop runtime", "", "[Service]", "Type=simple", "ExecStart=" + shlex.join([part.replace('%', '%%') for part in command]), "Restart=on-failure", "RestartSec=5", "", "[Install]", "WantedBy=default.target", ""))
        destination.write_text(unit, encoding="utf-8")
    return destination


def command(config: RuntimeConfig, label: str, action: str) -> dict[str, str]:
    label = _label(label)
    _directory, definition = _paths(label)
    if action == "render":
        return {"definition": str(render(config, label)), "state": "rendered"}
    if action in {"install", "uninstall"}:
        status = RuntimeSupervisor(config).status()
        if status.get("supervisor_live") or any(status.get("live", {}).values()):
            raise DesktopRuntimeError("safely stop the current runtime before installing or removing its sign-in service")
    if action == "install":
        registered_task = _windows_registered_task(config, label) if os.name == "nt" else None
        definition = render(config, label)
        if sys.platform == "darwin":
            subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(definition)], check=True, capture_output=True, text=True, timeout=15)
        elif os.name == "nt":
            task_name = registered_task or f"\\{label}"
            create = ["schtasks", "/Create", "/TN", task_name, "/XML", str(definition)]
            if registered_task is not None:
                create.append("/F")
            subprocess.run(create, check=True, capture_output=True, text=True, timeout=15)
            subprocess.run(["schtasks", "/Run", "/TN", task_name], check=True, capture_output=True, text=True, timeout=15)
        else:
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, capture_output=True, text=True, timeout=15)
            subprocess.run(["systemctl", "--user", "enable", "--now", label], check=True, capture_output=True, text=True, timeout=15)
        return {"definition": str(definition), "state": "installed"}
    if action == "uninstall":
        if definition.exists() and not _is_owned_definition(definition):
            raise DesktopRuntimeError(f"refusing to remove non-Pelagia service definition: {definition}")
        if definition.exists() and not _matches_configuration(definition, config):
            raise DesktopRuntimeError("service belongs to another configuration; remove it using its original configuration")
        registered_task = _windows_registered_task(config, label) if os.name == "nt" else None
        if sys.platform == "darwin" and definition.exists():
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(definition)], check=True, capture_output=True, text=True, timeout=15)
        elif os.name == "nt":
            if registered_task is not None:
                subprocess.run(["schtasks", "/Delete", "/TN", registered_task, "/F"], check=True, capture_output=True, text=True, timeout=15)
        elif definition.exists():
            subprocess.run(["systemctl", "--user", "disable", "--now", label], check=True, capture_output=True, text=True, timeout=15)
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, capture_output=True, text=True, timeout=15)
        definition.unlink(missing_ok=True)
        return {"definition": str(definition), "state": "uninstalled"}
    raise DesktopRuntimeError("service action must be render, install, or uninstall")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Manage a user-scoped Pelagia desktop service.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--label", default="org.icyseas.pelagia-server")
    parser.add_argument("action", choices=("render", "install", "uninstall"))
    args = parser.parse_args(argv)
    try:
        import json
        print(json.dumps(command(RuntimeConfig.load(args.config), args.label, args.action), sort_keys=True))
    except (DesktopRuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}, sort_keys=True), file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
