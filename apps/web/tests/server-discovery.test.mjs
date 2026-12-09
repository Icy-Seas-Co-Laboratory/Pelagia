import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseDiscovery, createDiscoveryLoader } from '../src/lib/server/discovery.ts';
import { readServerEntries, discoveredServerDirectory } from '../src/lib/server/server-directory.ts';
import { groupServersByAccess } from '../src/lib/connection-directory.ts';

const valid = (overrides = {}) => ({
  schema_version: 1,
  name: 'Pelagia Network',
  description: 'Directory',
  instances: [{ name: 'Demo', url: 'https://demo.example/api', description: 'Public', access: ['public', 'bogus', 'public'], default: true, credentials: { username: 'demo', password: ' demo ' } }],
  ...overrides
});

test('parseDiscovery validates schema and filters unsafe metadata', () => {
  const parsed = parseDiscovery(valid({ instances: [
    ...valid().instances,
    { name: 'bad', url: 'ftp://remote.example/api' },
    { name: 'local', url: 'http://localhost:8000', access: ['localhost', 4] },
    { name: 'secret', url: 'https://secret.example', credentials: { username: 'u' } }
  ] }));
  assert.equal(parsed.instances.length, 3);
  assert.equal(parsed.rejected, 1);
  assert.deepEqual(parsed.instances[0].access, ['public']);
  assert.deepEqual(parsed.instances[0].credentials, [{ username: 'demo', password: ' demo ' }]);
  assert.equal(parsed.instances[1].url, 'http://localhost:8000');
  assert.equal(parsed.instances[2].credentials, undefined);
  assert.throws(() => parseDiscovery({ ...valid(), schema_version: 2 }));
  assert.throws(() => parseDiscovery({ ...valid(), instances: Array(101).fill(valid().instances[0]) }));
});

test('readServerEntries strips discovery-only credentials and metadata', () => {
  const [entry] = readServerEntries(JSON.stringify([{ name: 'Demo', url: 'https://demo.example', credentials: { username: 'u', password: 'p' }, default: true }]));
  assert.deepEqual(entry, { name: 'Demo', url: 'https://demo.example' });
});

test('server picker groups the local API before VPN and public endpoints', () => {
  const groups = groupServersByAccess([
    { name: 'Demo', url: 'https://demo.example/api', access: ['public'] },
    { name: 'VPN', url: 'https://vpn.example/api', access: ['vpn'] },
    { name: 'Lab network', url: 'http://lab.example/api', access: ['lan'] },
    { name: 'Unclassified', url: 'https://elsewhere.example/api' },
    { name: 'Workstation', url: 'http://localhost:8000' },
    { name: 'This Pelagia server', url: '/api' },
  ]);
  assert.deepEqual(groups.map(({ label, servers }) => [label, servers.map((entry) => entry.name)]), [
    ['Local', ['This Pelagia server', 'Workstation']],
    ['LAN', ['Lab network']],
    ['VPN', ['VPN']],
    ['Public', ['Demo']],
    ['Other', ['Unclassified']],
  ]);
});

test('discovery accepts VPN HTTP endpoints and named account arrays', () => {
  const accounts = [
    { name: 'Demo Viewer', username: 'demo-viewer', password: 'demo', role: 'viewer' },
    { name: 'Demo Admin', username: 'demo-admin', password: 'demo', role: 'admin' }
  ];
  const parsed = parseDiscovery(valid({ instances: [
    { name: 'VPN', url: 'http://100.64.0.22/pelagia/api/', access: ['vpn'], credentials: [...accounts, null, { username: 'missing-password' }] },
    { name: 'Internal', url: 'http://pelagia-dev.internal:8000', access: ['lan'] }
  ] }));
  assert.equal(parsed.rejected, 0);
  assert.equal(parsed.instances[0].url, 'http://100.64.0.22/pelagia/api');
  assert.deepEqual(parsed.instances[0].credentials, accounts);
  assert.equal(parsed.instances[1].url, 'http://pelagia-dev.internal:8000');
  assert.equal(readServerEntries('[{"name":"Personal VPN","url":"http://100.64.0.29/pelagia/api/"}]')[0].url, 'http://100.64.0.29/pelagia/api');
  assert.equal(parseDiscovery(valid({ instances: [{ name: 'Many accounts', url: 'https://demo.example', credentials: Array(21).fill(accounts[0]) }] })).instances[0].credentials.length, 20);
  for (const url of ['http://user:password@100.64.0.22/api', 'http://100.64.0.22/api?token=x', 'http://100.64.0.22/api#fragment', 'javascript:alert(1)']) {
    assert.equal(parseDiscovery(valid({ instances: [{ name: 'Unsafe', url }] })).rejected, 1);
  }
});

function response(body, status = 200, headers = {}) {
  const bytes = new TextEncoder().encode(JSON.stringify(body));
  return new Response(new ReadableStream({ start(controller) { controller.enqueue(bytes); controller.close(); } }), { status, headers: { 'content-type': 'application/json', 'content-length': String(bytes.byteLength), ...headers } });
}

test('discovery loader omits credentials, rejects redirects, limits body and deduplicates concurrent fetches', async () => {
  let calls = 0; const options = [];
  const loader = createDiscoveryLoader(async (_url, init) => { calls++; options.push(init); return response(valid()); });
  const [a, b] = await Promise.all([loader('https://directory.example/discovery.json'), loader('https://directory.example/discovery.json')]);
  assert.equal(calls, 1); assert.strictEqual(a, b); assert.equal(options[0].credentials, 'omit'); assert.equal(options[0].redirect, 'error');
  assert.equal('source' in a, false);
  const tooLarge = createDiscoveryLoader(async () => new Response('x', { status: 200, headers: { 'content-length': '200000' } }));
  assert.equal((await tooLarge('https://directory.example/discovery.json')).status, 'unavailable');
  const redirect = createDiscoveryLoader(async () => new Response(null, { status: 302 }));
  assert.equal((await redirect('https://directory.example/discovery.json')).status, 'unavailable');
});

test('discovery loader caches failures briefly and validates HTTPS source', async () => {
  let calls = 0; let now = 0;
  const loader = createDiscoveryLoader(async () => { calls++; throw new Error('offline'); }, () => now);
  await loader('https://directory.example/discovery.json'); await loader('https://directory.example/discovery.json');
  assert.equal(calls, 1); now = 31_000; await loader('https://directory.example/discovery.json'); assert.equal(calls, 2);
  let invalidCalls = 0;
  const invalid = createDiscoveryLoader(async () => { invalidCalls++; throw new Error('must not call'); });
  assert.equal((await invalid('http://directory.example/discovery.json')).status, 'unavailable');
  assert.equal((await invalid('https://directory.example/discovery.json?token=private')).status, 'unavailable');
  assert.equal(invalidCalls, 0);
});

test('discovery loader caches successful results for five minutes', async () => {
  let calls = 0; let now = 0;
  const loader = createDiscoveryLoader(async () => { calls++; return response(valid()); }, () => now);
  await loader('https://directory.example/discovery.json'); await loader('https://directory.example/discovery.json');
  assert.equal(calls, 1); now = 300_001; await loader('https://directory.example/discovery.json'); assert.equal(calls, 2);
});

test('discovery loader rejects streamed bodies that exceed the limit without a content length', async () => {
  const loader = createDiscoveryLoader(async () => new Response(new ReadableStream({
    start(controller) { controller.enqueue(new Uint8Array(128 * 1024)); controller.enqueue(new Uint8Array(1)); controller.close(); }
  }), { status: 200 }));
  assert.equal((await loader('https://directory.example/discovery.json')).status, 'unavailable');
});

test('discovered directory keeps configured precedence and deduplicates personal entries', async () => {
  const old = { secret: process.env.PELAGIA_DESKTOP_SECRET, directory: process.env.PELAGIA_SERVER_DIRECTORY, discovery: process.env.PELAGIA_DISCOVERY_URL };
  try {
    delete process.env.PELAGIA_DESKTOP_SECRET;
    process.env.PELAGIA_SERVER_DIRECTORY = '[{"name":"Configured","url":"https://demo.example/api"}]';
    process.env.PELAGIA_DISCOVERY_URL = 'https://directory.example/discovery.json';
    const fixture = async () => ({ source: 'https://directory.example/discovery.json', status: 'available', directory: { name: 'Network', instances: [
      { name: 'Discovered', url: 'https://demo.example/api' },
      { name: 'Other', url: 'https://other.example/api', default: true }
    ], rejected: 0 } });
    const result = await discoveredServerDirectory(readServerEntries('[{"name":"Other label","url":"https://other.example/api"}]'), fixture);
    assert.deepEqual(result.servers, [
      { name: 'This Pelagia server', url: '/api', default: false },
      { name: 'Configured', url: 'https://demo.example/api', default: true },
      { name: 'Other', url: 'https://other.example/api', default: false }
    ]);
    assert.equal(result.discovery.status, 'available');
  } finally {
    for (const [key, value] of Object.entries({ PELAGIA_DESKTOP_SECRET: old.secret, PELAGIA_SERVER_DIRECTORY: old.directory, PELAGIA_DISCOVERY_URL: old.discovery })) { if (value === undefined) delete process.env[key]; else process.env[key] = value; }
  }
});

test('empty discovery source skips loading for a browser deployment', async () => {
  const old = { secret: process.env.PELAGIA_DESKTOP_SECRET, directory: process.env.PELAGIA_SERVER_DIRECTORY, discovery: process.env.PELAGIA_DISCOVERY_URL };
  try {
    delete process.env.PELAGIA_DESKTOP_SECRET; delete process.env.PELAGIA_SERVER_DIRECTORY; process.env.PELAGIA_DISCOVERY_URL = '';
    let called = false;
    const result = await discoveredServerDirectory(readServerEntries('[]'), async () => { called = true; throw new Error('must not call'); });
    assert.equal(called, false); assert.equal(result.discovery, null); assert.deepEqual(result.servers, [{ name: 'This Pelagia server', url: '/api' }]);
  } finally {
    for (const [key, value] of Object.entries({ PELAGIA_DESKTOP_SECRET: old.secret, PELAGIA_SERVER_DIRECTORY: old.directory, PELAGIA_DISCOVERY_URL: old.discovery })) { if (value === undefined) delete process.env[key]; else process.env[key] = value; }
  }
});

test('successful discovery keeps the local API first and preserves its default selection', async () => {
  const old = { secret: process.env.PELAGIA_DESKTOP_SECRET, directory: process.env.PELAGIA_SERVER_DIRECTORY, discovery: process.env.PELAGIA_DISCOVERY_URL };
  try {
    delete process.env.PELAGIA_DESKTOP_SECRET; delete process.env.PELAGIA_SERVER_DIRECTORY; process.env.PELAGIA_DISCOVERY_URL = 'https://directory.example/discovery.json';
    const fixture = async () => ({ source: process.env.PELAGIA_DISCOVERY_URL, status: 'available', directory: { name: 'Network', instances: [{ name: 'Demo', url: 'https://demo.example/api', default: true }], rejected: 0 } });
    const result = await discoveredServerDirectory(readServerEntries('[{"name":"Workstation","url":"http://localhost:8000/"}]'), fixture);
    assert.deepEqual(result.servers, [
      { name: 'This Pelagia server', url: '/api' },
      { name: 'Demo', url: 'https://demo.example/api', default: true },
      { name: 'Workstation', url: 'http://localhost:8000' }
    ]);
  } finally {
    for (const [key, value] of Object.entries({ PELAGIA_DESKTOP_SECRET: old.secret, PELAGIA_SERVER_DIRECTORY: old.directory, PELAGIA_DISCOVERY_URL: old.discovery })) { if (value === undefined) delete process.env[key]; else process.env[key] = value; }
  }
});

test('failed discovery retains /api fallback and personal servers', async () => {
  const old = { secret: process.env.PELAGIA_DESKTOP_SECRET, directory: process.env.PELAGIA_SERVER_DIRECTORY, discovery: process.env.PELAGIA_DISCOVERY_URL };
  try {
    delete process.env.PELAGIA_DESKTOP_SECRET; delete process.env.PELAGIA_SERVER_DIRECTORY; process.env.PELAGIA_DISCOVERY_URL = 'https://directory.example/discovery.json';
    const result = await discoveredServerDirectory(readServerEntries('[{"name":"Workstation","url":"http://localhost:8000/"}]'), async () => ({ source: process.env.PELAGIA_DISCOVERY_URL, status: 'unavailable' }));
    assert.deepEqual(result.servers, [{ name: 'This Pelagia server', url: '/api' }, { name: 'Workstation', url: 'http://localhost:8000' }]);
    assert.equal(result.discovery.status, 'unavailable');
  } finally {
    for (const [key, value] of Object.entries({ PELAGIA_DESKTOP_SECRET: old.secret, PELAGIA_SERVER_DIRECTORY: old.directory, PELAGIA_DISCOVERY_URL: old.discovery })) { if (value === undefined) delete process.env[key]; else process.env[key] = value; }
  }
});

test('explicitly disabled discovery keeps the desktop gateway usable', async () => {
  const old = { secret: process.env.PELAGIA_DESKTOP_SECRET, directory: process.env.PELAGIA_SERVER_DIRECTORY, discovery: process.env.PELAGIA_DISCOVERY_URL };
  try {
    process.env.PELAGIA_DESKTOP_SECRET = 'desktop';
    process.env.PELAGIA_SERVER_DIRECTORY = '[{"name":"Configured","url":"/api"}]';
    process.env.PELAGIA_DISCOVERY_URL = '';
    let called = false;
    const result = await discoveredServerDirectory(readServerEntries('[]'), async () => { called = true; throw new Error('must not call'); });
    assert.equal(result.discovery, null); assert.deepEqual(result.servers, [{ name: 'Configured', url: '/api' }]);
    assert.equal(called, false);
  } finally {
    for (const [key, value] of Object.entries({ PELAGIA_DESKTOP_SECRET: old.secret, PELAGIA_SERVER_DIRECTORY: old.directory, PELAGIA_DISCOVERY_URL: old.discovery })) { if (value === undefined) delete process.env[key]; else process.env[key] = value; }
  }
});

test('desktop discovery advertises only the selected endpoint through its private gateway', async () => {
  const keys = ['PELAGIA_DESKTOP_SECRET', 'PELAGIA_DESKTOP_API', 'PELAGIA_SERVER_DIRECTORY', 'PELAGIA_DISCOVERY_URL'];
  const saved = Object.fromEntries(keys.map((key) => [key, process.env[key]]));
  try {
    process.env.PELAGIA_DESKTOP_SECRET = 'desktop';
    process.env.PELAGIA_DESKTOP_API = 'http://100.64.0.22/pelagia/api/';
    process.env.PELAGIA_SERVER_DIRECTORY = '[{"name":"Gateway","url":"/api"}]';
    process.env.PELAGIA_DISCOVERY_URL = 'https://directory.example/discovery.json';
    const selected = { name: 'VPN workstation', url: 'http://100.64.0.22/pelagia/api', access: ['vpn'], credentials: [{ username: 'guest', password: 'public-demo' }] };
    let calls = 0;
    const loader = async () => { calls++; return { status: 'available', directory: { name: 'Network', instances: [selected, {name:'Another', url:'https://other.example/api'}], rejected:0 } }; };
    const result = await discoveredServerDirectory([{ name: 'Personal', url: 'https://personal.example/api' }], loader);
    assert.equal(calls, 1);
    assert.equal(result.discovery.directory.name, 'Network');
    assert.deepEqual(result.discovery.directory.instances, []);
    assert.ok(!JSON.stringify(result).includes('other.example'));
    assert.ok(!JSON.stringify(result).includes(selected.url));
    assert.deepEqual(result.servers, [{ ...selected, url: '/api' }]);
    process.env.PELAGIA_DESKTOP_API = 'https://other.example/api';
    assert.deepEqual((await discoveredServerDirectory([], loader)).servers, [{ name: 'Another', url: '/api' }]);
    assert.deepEqual((await discoveredServerDirectory([], async () => ({status:'unavailable'}))).servers, [{name:'Gateway',url:'/api'}]);
  } finally {
    for (const key of keys) { if (saved[key] === undefined) delete process.env[key]; else process.env[key] = saved[key]; }
  }
});
