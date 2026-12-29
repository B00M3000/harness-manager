// Opens one port of a project: node -e "$(cat relay.js)" PROJECT-CONTAINER PORT
// Runs in its own small container on the project's network, so the project never has to restart.
// The project's portd.py listens on 19999. Its first line says which port to connect to.
const net = require('net');
const [host, port, door = 19999] = process.argv.slice(require.main ? 2 : 1);   // with -e there is no file among them

net.createServer({ allowHalfOpen: true, noDelay: true }, (client) => {
  // By name every time: the project can get another address when it restarts.
  const project = net.connect({ host, port: Number(door), allowHalfOpen: true, noDelay: true });
  project.write(port + '\n');
  client.pipe(project).pipe(client);   // also passes on when one side has finished sending
  client.on('error', () => project.destroy());
  project.on('error', () => client.destroy());
}).listen(Number(port), '0.0.0.0', () => console.log(`${port} -> ${host}`));

process.on('SIGTERM', () => process.exit(0));
