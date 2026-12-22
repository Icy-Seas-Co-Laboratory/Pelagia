#!/usr/bin/env node

const { spawnSync } = require('node:child_process');
const { closeSync, copyFileSync, mkdtempSync, openSync, readSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { extname, join, resolve } = require('node:path');

function isWindowsExecutable(path) {
  const file = openSync(path, 'r');
  try {
    const header = Buffer.alloc(64);
    if (readSync(file, header, 0, header.length, 0) !== header.length ||
        header.toString('ascii', 0, 2) !== 'MZ') return false;
    const signature = Buffer.alloc(4);
    return readSync(file, signature, 0, signature.length, header.readUInt32LE(60)) === 4 &&
      signature.toString('ascii') === 'PE\0\0';
  } finally {
    closeSync(file);
  }
}

const delegate = process.env.WINDOWS_SIGNER_DELEGATE;
if (!delegate || process.argv.length !== 3) throw new Error('Expected the configured signing delegate and one input file.');

const input = resolve(process.argv[2]);
const extension = extname(input).toLowerCase();
let directory;
try {
  let target = input;
  // NSIS passes its uninstaller to the signer as a temporary file. CodeSignTool
  // selects its signing format by extension, so give the same PE bytes an .exe name.
  if (extension === '.tmp' || extension === '') {
    if (!isWindowsExecutable(input)) throw new Error('The NSIS temporary signing input is not a Windows executable.');
    directory = mkdtempSync(join(tmpdir(), 'pelagia-nsis-uninstaller-'));
    target = join(directory, 'uninstaller.exe');
    copyFileSync(input, target);
  }
  const result = spawnSync(process.execPath, [delegate, target], { stdio: 'inherit', windowsHide: true });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exitCode = result.status ?? 1;
  else if (directory) copyFileSync(target, input);
} finally {
  if (directory) rmSync(directory, { recursive: true, force: true });
}
