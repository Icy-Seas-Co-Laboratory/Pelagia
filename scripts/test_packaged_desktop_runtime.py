#!/usr/bin/env python3
"""Run runtime lifecycle tests against the assembled package, outside its checkout."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--resources', type=Path, required=True)
    parser.add_argument('--uv', default='uv')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    resources = args.resources.resolve()
    manifest = json.loads((resources / 'runtime-manifest.json').read_text())
    interpreter = (resources / manifest['python']).resolve()
    if not interpreter.is_relative_to(resources) or not interpreter.is_file():
        raise SystemExit('Private interpreter is missing or outside the resource directory.')
    with tempfile.TemporaryDirectory(prefix='pelagia-packaged-tests-') as temporary:
        temporary = Path(temporary)
        tools = temporary / 'tools'
        subprocess.run([args.uv, 'pip', 'install', '--target', str(tools), 'pytest>=8,<9'], check=True)
        tests = temporary / 'test_desktop_runtime.py'
        shutil.copy2(root / 'tests/test_desktop_runtime.py', tests)
        service_tests = temporary / 'test_desktop_service.py'
        shutil.copy2(root / 'tests/test_desktop_service.py', service_tests)
        output_tests = temporary / 'test_output.py'
        shutil.copy2(root / 'tests/test_output.py', output_tests)
        environment = {key: value for key, value in os.environ.items() if key not in {'PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', 'PELAGIA_CONFIG', 'PELAGIA_DESKTOP_RUNTIME_CONFIG'}}
        # Only test tooling is added; Pelagia itself must come from the bundle.
        environment['PYTHONPATH'] = str(tools)
        environment['PYTHONNOUSERSITE'] = '1'
        environment['PYTHONDONTWRITEBYTECODE'] = '1'
        try:
            result = subprocess.run(
                [
                    str(interpreter), '-B', '-m', 'pytest',
                    str(tests), str(service_tests), str(output_tests),
                    '-q', '--basetemp', str(temporary / 'state'),
                ],
                cwd=temporary,
                env=environment,
            )
            if result.returncode:
                failure_logs = root / '.cache/desktop/packaged-runtime-failure-logs'
                failure_logs.mkdir(parents=True, exist_ok=True)
                for log in temporary.rglob('*.log'):
                    destination = failure_logs / log.relative_to(temporary)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(log, destination)
                print(f'Packaged runtime diagnostic logs retained under {failure_logs}', flush=True)
                raise SystemExit(result.returncode)
        finally:
            # A failed lifecycle assertion must not orphan its detached test
            # supervisor. Only birth-matched records in this private test root
            # are eligible; never inspect or stop a real installation.
            cleanup = r'''
import json, pathlib, psutil, sys
root = pathlib.Path(sys.argv[1])
for file in root.rglob('runtime.json'):
    try:
        state=json.loads(file.read_text())
        records=list(state.get('services', {}).values())+[state.get('supervisor', {})]
        for record in records:
            try:
                process=psutil.Process(int(record['pid']))
                if record.get('birth_token') == f'{process.pid}:{process.create_time():.6f}':
                    for child in process.children(recursive=True):
                        try: child.kill()
                        except psutil.Error: pass
                    process.kill()
            except (KeyError, ValueError, psutil.Error): pass
    except (ValueError, OSError): pass
'''
            subprocess.run([str(interpreter), '-I', '-B', '-c', cleanup, str(temporary)], cwd=temporary, env=environment, timeout=15, check=True)


if __name__ == '__main__':
    main()
