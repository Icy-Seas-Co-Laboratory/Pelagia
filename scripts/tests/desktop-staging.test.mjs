import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { test } from 'node:test';
import { nodeArtifact, verifyArtifact } from '../prepare_desktop_client.mjs';

test('portable Node target selection includes Windows executable and supported Unix archives', () => {
  assert.equal(nodeArtifact('win32', 'x64'), 'win-x64/node.exe');
  assert.match(nodeArtifact('darwin', 'arm64'), /darwin-arm64\.tar\.gz$/);
  assert.match(nodeArtifact('linux', 'x64'), /linux-x64\.tar\.gz$/);
  assert.throws(() => nodeArtifact('linux', 'mips'));
});
test('runtime artifacts must match their exact official checksum entry', () => {
  const bytes = Buffer.from('runtime'), hash = createHash('sha256').update(bytes).digest('hex');
  verifyArtifact(bytes, `${hash}  node.tar.gz\n`, 'node.tar.gz');
  assert.throws(() => verifyArtifact(Buffer.from('changed'), `${hash}  node.tar.gz`, 'node.tar.gz'));
  assert.throws(() => verifyArtifact(bytes, `${hash}  other.tar.gz`, 'node.tar.gz'));
});
