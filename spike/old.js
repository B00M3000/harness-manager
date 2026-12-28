// Runs in the 0.2.2 project: a web server on the published port, and two probes.
const http = require('http'), net = require('net'), fs = require('fs'), log = process.argv[2];
const say = (t, name, ok) => fs.appendFileSync(log, `${t / 1000} ${name} ${ok ? 'ok' : 'fail'}\n`);
http.createServer((q, r) => r.end('old')).listen(8123, '0.0.0.0');
setInterval(() => {                       // name lookup and connection to the private Docker
  const t = Date.now(); let done = false;
  const end = ok => { if (!done) { done = true; say(t, 'old-docker', ok); s.destroy(); } };
  const s = net.connect(2376, 'docker', () => end(true)); s.on('error', () => end(false)); setTimeout(() => end(false), 2000);
}, 400);
setInterval(() => {
  const t = Date.now(); let done = false;
  const end = ok => { if (!done) { done = true; say(t, 'old-inet', ok); q.destroy(); } };
  const q = http.get({ host: 'deb.debian.org', path: '/', agent: false }, r => { r.resume(); end(r.statusCode === 200); });
  q.on('error', () => end(false)); setTimeout(() => end(false), 4000);
}, 3000);
