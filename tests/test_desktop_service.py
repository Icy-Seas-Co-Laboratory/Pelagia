from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as xml

import pytest

from Pelagia.desktop.runtime import DesktopRuntimeError, RuntimeConfig, RuntimeSupervisor
from Pelagia.desktop import service


def config(tmp_path, name):
    path = tmp_path / f'{name}.json'
    path.write_text(json.dumps({
        'version': 1, 'state_directory': str(tmp_path / name),
        'pelagia_config': str(tmp_path / 'pelagia.toml'), 'python': sys.executable,
        'api': {'enabled': False},
    }))
    return RuntimeConfig.load(path)


def test_service_install_cannot_interrupt_a_live_runtime(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition = tmp_path / 'service.plist'
    definition.write_text('existing definition')
    monkeypatch.setattr(service, '_paths', lambda _: (tmp_path, definition))
    monkeypatch.setattr(RuntimeSupervisor, 'status', lambda _: {'supervisor_live': True, 'live': {'api': True}})
    monkeypatch.setattr(service.subprocess, 'run', lambda *a, **k: pytest.fail('No OS mutation is permitted while the runtime is live'))
    with pytest.raises(DesktopRuntimeError, match='safely stop'):
        service.command(settings, 'org.icyseas.pelagia-server', 'install')
    assert definition.read_text() == 'existing definition'


def test_service_name_cannot_be_reassigned_to_a_different_configuration(tmp_path, monkeypatch):
    definition = tmp_path / 'service.plist'
    monkeypatch.setattr(service, '_paths', lambda _: (tmp_path, definition))
    monkeypatch.setattr(service.sys, 'platform', 'darwin')
    service.render(config(tmp_path, 'first'), 'org.icyseas.pelagia-server')
    original = definition.read_bytes()
    with pytest.raises(DesktopRuntimeError, match='another configuration'):
        service.render(config(tmp_path, 'second'), 'org.icyseas.pelagia-server')
    assert definition.read_bytes() == original


def test_service_uninstall_removes_autostart_definition_and_keeps_os_output_private(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition = tmp_path / 'service.unit'
    monkeypatch.setattr(service, '_paths', lambda _: (tmp_path, definition))
    monkeypatch.setattr(service.sys, 'platform', 'linux')
    monkeypatch.setattr(service.os, 'name', 'posix')
    service.render(settings, 'org.icyseas.pelagia-server')
    calls = []

    def run(args, **options):
        assert options['check'] and options['capture_output'] and options['timeout'] == 15
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, 'OS status is not JSON', '')

    monkeypatch.setattr(service.subprocess, 'run', run)
    result = service.command(settings, 'org.icyseas.pelagia-server', 'uninstall')
    assert result['state'] == 'uninstalled'
    assert not definition.exists()
    assert calls[0] == ['systemctl', '--user', 'disable', '--now', 'org.icyseas.pelagia-server']


def test_failed_service_removal_keeps_definition_for_retry(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition = tmp_path / 'service.unit'
    monkeypatch.setattr(service, '_paths', lambda _: (tmp_path, definition))
    monkeypatch.setattr(service.sys, 'platform', 'linux')
    monkeypatch.setattr(service.os, 'name', 'posix')
    service.render(settings, 'org.icyseas.pelagia-server')

    def denied(args, **_):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(service.subprocess, 'run', denied)
    with pytest.raises(subprocess.CalledProcessError):
        service.command(settings, 'org.icyseas.pelagia-server', 'uninstall')
    assert definition.exists()


def _windows(tmp_path, monkeypatch, settings):
    definition = tmp_path / 'service.xml'
    monkeypatch.setattr(service, '_paths', lambda _: (tmp_path, definition))
    monkeypatch.setattr(service.sys, 'platform', 'win32')
    monkeypatch.setattr(service.os, 'name', 'nt')
    monkeypatch.setattr(RuntimeSupervisor, 'status', lambda _: {'supervisor_live': False, 'live': {}})
    monkeypatch.setattr(service, '_windows_sid', lambda: 'S-1-5-21-12345')
    return definition, f"PelagiaDesktopRuntime {service._configuration_id(settings)}"


def _task_xml(description):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{description}</Description></RegistrationInfo>
</Task>'''


def test_windows_definition_enables_restart_and_battery_safe_operation(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition, _description = _windows(tmp_path, monkeypatch, settings)

    service.render(settings, 'org.icyseas.pelagia-server')

    root = xml.parse(definition).getroot()
    values = {
        element.tag.rsplit('}', 1)[-1]: element.text
        for element in root.iter()
    }
    assert values['DisallowStartIfOnBatteries'] == 'false'
    assert values['StopIfGoingOnBatteries'] == 'false'
    assert values['StartWhenAvailable'] == 'true'
    assert values['Interval'] == 'PT1M'
    assert values['Count'] == '8'


@pytest.mark.parametrize('action,cached_definition', [('install', False), ('uninstall', True)])
def test_windows_refuses_foreign_registered_task_even_when_cache_looks_safe(
    tmp_path, monkeypatch, action, cached_definition,
):
    settings = config(tmp_path, 'runtime')
    definition, _description = _windows(tmp_path, monkeypatch, settings)
    if cached_definition:
        service.render(settings, 'org.icyseas.pelagia-server')
    calls = []

    def run(args, **_options):
        calls.append(args)
        if args == ['schtasks', '/Query', '/FO', 'CSV', '/NH']:
            return subprocess.CompletedProcess(args, 0, '"\\org.icyseas.pelagia-server","N/A","Ready"\n', '')
        if args[:3] == ['schtasks', '/Query', '/TN']:
            return subprocess.CompletedProcess(args, 0, _task_xml('Foreign task'), '')
        pytest.fail(f'unexpected OS mutation: {args}')

    monkeypatch.setattr(service.subprocess, 'run', run)

    with pytest.raises(DesktopRuntimeError, match='not owned'):
        service.command(settings, 'org.icyseas.pelagia-server', action)

    assert definition.exists() is cached_definition
    assert not any('/Create' in call or '/Delete' in call for call in calls)


def test_windows_fails_closed_when_registered_task_query_is_uncertain(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition, _description = _windows(tmp_path, monkeypatch, settings)

    def denied(args, **_options):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(service.subprocess, 'run', denied)

    with pytest.raises(DesktopRuntimeError, match='safely inspect'):
        service.command(settings, 'org.icyseas.pelagia-server', 'install')
    assert not definition.exists()


def test_windows_registered_task_ownership_accepts_utf16_xml_bytes(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    _definition, description = _windows(tmp_path, monkeypatch, settings)
    registered_xml = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
        f'<RegistrationInfo><Description>{description}</Description></RegistrationInfo>'
        '</Task>'
    ).encode('utf-16')

    def run(args, **options):
        if args == ['schtasks', '/Query', '/FO', 'CSV', '/NH']:
            assert options['text'] is True
            return subprocess.CompletedProcess(args, 0, '"\\org.icyseas.pelagia-server","N/A","Ready"\n', '')
        assert args == ['schtasks', '/Query', '/TN', '\\org.icyseas.pelagia-server', '/XML']
        assert 'text' not in options
        return subprocess.CompletedProcess(args, 0, registered_xml, b'')

    monkeypatch.setattr(service.subprocess, 'run', run)

    assert service._windows_registered_task(settings, 'org.icyseas.pelagia-server') == '\\org.icyseas.pelagia-server'


def test_windows_replaces_and_runs_only_matching_registered_task(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition, description = _windows(tmp_path, monkeypatch, settings)
    calls = []

    def run(args, **_options):
        calls.append(args)
        if args == ['schtasks', '/Query', '/FO', 'CSV', '/NH']:
            return subprocess.CompletedProcess(args, 0, '"\\ORG.ICYSEAS.PELAGIA-SERVER","N/A","Ready"\n', '')
        if args[:3] == ['schtasks', '/Query', '/TN']:
            return subprocess.CompletedProcess(args, 0, _task_xml(description), '')
        return subprocess.CompletedProcess(args, 0, '', '')

    monkeypatch.setattr(service.subprocess, 'run', run)
    result = service.command(settings, 'org.icyseas.pelagia-server', 'install')

    assert result['state'] == 'installed'
    assert calls[-2] == [
        'schtasks', '/Create', '/TN', '\\ORG.ICYSEAS.PELAGIA-SERVER',
        '/XML', str(definition), '/F',
    ]
    assert calls[-1] == ['schtasks', '/Run', '/TN', '\\ORG.ICYSEAS.PELAGIA-SERVER']


def test_windows_creates_absent_task_without_force_overwrite(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition, _description = _windows(tmp_path, monkeypatch, settings)
    calls = []

    def run(args, **_options):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, '', '')

    monkeypatch.setattr(service.subprocess, 'run', run)
    service.command(settings, 'org.icyseas.pelagia-server', 'install')

    assert calls[-2] == [
        'schtasks', '/Create', '/TN', '\\org.icyseas.pelagia-server',
        '/XML', str(definition),
    ]
    assert '/F' not in calls[-2]


def test_windows_deletes_matching_registered_task_without_cached_definition(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition, description = _windows(tmp_path, monkeypatch, settings)
    calls = []

    def run(args, **_options):
        calls.append(args)
        if args == ['schtasks', '/Query', '/FO', 'CSV', '/NH']:
            return subprocess.CompletedProcess(args, 0, '"\\org.icyseas.pelagia-server","N/A","Ready"\n', '')
        if args[:3] == ['schtasks', '/Query', '/TN']:
            return subprocess.CompletedProcess(args, 0, _task_xml(description), '')
        return subprocess.CompletedProcess(args, 0, '', '')

    monkeypatch.setattr(service.subprocess, 'run', run)
    result = service.command(settings, 'org.icyseas.pelagia-server', 'uninstall')

    assert result['state'] == 'uninstalled'
    assert calls[-1] == ['schtasks', '/Delete', '/TN', '\\org.icyseas.pelagia-server', '/F']
    assert not definition.exists()


def test_windows_removes_cached_definition_when_registered_task_is_absent(tmp_path, monkeypatch):
    settings = config(tmp_path, 'runtime')
    definition, _description = _windows(tmp_path, monkeypatch, settings)
    service.render(settings, 'org.icyseas.pelagia-server')
    calls = []

    def run(args, **_options):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, '', '')

    monkeypatch.setattr(service.subprocess, 'run', run)
    result = service.command(settings, 'org.icyseas.pelagia-server', 'uninstall')

    assert result['state'] == 'uninstalled'
    assert calls == [['schtasks', '/Query', '/FO', 'CSV', '/NH']]
    assert not definition.exists()
