// This file is copied beside the production web/ directory during assembly.
import { createServer } from 'node:http';
import { handler } from './web/handler.js';

const port = Number(process.env.PORT);
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('A private loopback port is required.');
const parent = process.ppid;
const listeners = [];
let accepting = false;

function listen(host) {
  return new Promise((resolve, reject) => {
    const server = createServer((request, response) => {
      if (!accepting) { response.writeHead(503); response.end('Starting'); return; }
      handler(request, response);
    });
    server.once('error', reject);
    server.listen(port, host, () => { server.removeListener('error', reject); listeners.push(server); resolve(server); });
  });
}

// WebKit resolves randomized .localhost hosts to ::1 first, while other
// WebViews may prefer IPv4. Bind both loopback interfaces, never all interfaces.
await listen('127.0.0.1');
try { await listen('::1'); }
catch (error) {
  if (!['EAFNOSUPPORT', 'EADDRNOTAVAIL'].includes(error.code)) throw error;
}
accepting = true;

function stop() {
  for (const server of listeners) { server.closeAllConnections(); server.close(); }
  process.exit(0);
}
process.on('SIGTERM', stop);
process.on('SIGINT', stop);
setInterval(() => { try { process.kill(parent, 0); } catch { stop(); } }, 2000).unref();
