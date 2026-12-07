import assert from 'node:assert/strict';
import { test } from 'node:test';
import { get } from 'svelte/store';
import { desktopDownload, streamDesktopDownload } from '../src/lib/downloads.ts';

function bridgeFor({ begin = 'opaque-transfer', onWrite } = {}) {
  const calls = []; let written = 0;
  return { calls, invoke: async (command, args, options) => {
    calls.push({ command, args, options });
    if (command === 'download_begin') return begin;
    if (command === 'download_write') {
      written += args.byteLength;
      await onWrite?.(args);
      return written;
    }
  } };
}

test('native chooser cancellation makes no network request and exposes no path', async () => {
  const bridge = bridgeFor({ begin: null }); let fetched = false;
  await assert.rejects(streamDesktopDownload('export.zip', new AbortController().signal, async () => {
    fetched = true; return new Response('data');
  }, bridge.invoke), { name: 'AbortError' });
  assert.equal(fetched, false);
  assert.deepEqual(bridge.calls.map((call) => call.command), ['download_begin']);
  assert.deepEqual(bridge.calls[0].args, { suggestedName: 'export.zip', expectedBytes: null });
  assert.equal(get(desktopDownload), null);
});

test('native streams split large responses, preserve bytes and sequence, then commit', async () => {
  const bytes = Uint8Array.from({ length: 2 * 1024 * 1024 + 11 }, (_, index) => index % 251);
  const bridge = bridgeFor(); const progress = [];
  const unsubscribe = desktopDownload.subscribe((value) => { if (value) progress.push({ ...value }); });
  try {
    await streamDesktopDownload('export.zip', new AbortController().signal, async () => {
      assert.equal(bridge.calls[0].command, 'download_begin');
      return new Response(bytes, { headers: { 'content-length': String(bytes.length) } });
    }, bridge.invoke);
    const writes = bridge.calls.filter((call) => call.command === 'download_write');
    assert.ok(writes.length > 1);
    assert.deepEqual(Buffer.concat(writes.map((call) => Buffer.from(call.args))), Buffer.from(bytes));
    writes.forEach((call, index) => {
      assert.ok(call.args instanceof Uint8Array && call.args.length <= 64 * 1024);
      assert.equal(call.options.headers['x-pelagia-download-id'], 'opaque-transfer');
      assert.equal(call.options.headers['x-pelagia-download-sequence'], String(index));
    });
    assert.deepEqual(bridge.calls.at(-1), { command: 'download_finish', args: { id: 'opaque-transfer', expectedBytes: bytes.length }, options: undefined });
    assert.ok(progress.some((value) => value.phase === 'saving' && value.written > 0));
    assert.equal(progress.at(-1).phase, 'finishing');
    assert.equal(get(desktopDownload), null);
  } finally { unsubscribe(); }
});

test('cancelling a transfer aborts its reader and temporary native file without commit', async () => {
  let sourceCancelled = false, networkSignal;
  const bridge = bridgeFor({ onWrite: () => get(desktopDownload).cancel() });
  const source = new ReadableStream({
    start(controller) { controller.enqueue(new Uint8Array(128 * 1024)); },
    cancel() { sourceCancelled = true; }
  });
  await assert.rejects(streamDesktopDownload('export.zip', new AbortController().signal, async (signal) => {
    networkSignal = signal; return new Response(source);
  }, bridge.invoke), { name: 'AbortError' });
  assert.equal(networkSignal.aborted, true);
  assert.equal(sourceCancelled, true);
  assert.equal(bridge.calls.at(-1).command, 'download_abort');
  assert.ok(!bridge.calls.some((call) => call.command === 'download_finish'));
});

test('short and failed HTTP responses never commit a destination', async () => {
  for (const response of [new Response('short', { headers: { 'content-length': '20' } }), new Response('failure', { status: 503 })]) {
    const bridge = bridgeFor();
    await assert.rejects(streamDesktopDownload('export.zip', new AbortController().signal, async () => response, bridge.invoke));
    assert.equal(bridge.calls.at(-1).command, 'download_abort');
    assert.ok(!bridge.calls.some((call) => call.command === 'download_finish'));
  }
});

test('native write failures release the transfer and preserve the original error', async () => {
  const bridge = bridgeFor({ onWrite: () => { throw new Error('Device full'); } });
  await assert.rejects(streamDesktopDownload('export.zip', new AbortController().signal, async () => new Response('payload'), bridge.invoke), /Device full/);
  assert.equal(bridge.calls.at(-1).command, 'download_abort');
  assert.equal(get(desktopDownload), null);
});
