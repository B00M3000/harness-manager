# TEMPORARY. Answers like github.com and raw.githubusercontent.com for one repository:
#   once-github.py WWW CERT KEY
# WWW/releases has a folder for every release. The file "pre" in one makes it a pre-release.
# "latest" is the newest release that is not a pre-release, as on GitHub.
import http.server, os, re, ssl, sys
www, cert, key = sys.argv[1:]
repo = '/B00M3000/harness-manager'

def latest():
    names = [n for n in os.listdir(www + '/releases') if not os.path.exists(f'{www}/releases/{n}/pre')]
    return max(names, key=lambda n: [int(x) for x in n[1:].split('.')])

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        host, path = self.headers['Host'], self.path
        with open('/tmp/requests', 'a') as f: f.write(f'{host}{path}\n')
        def go(to): self.send_response(302); self.send_header('Location', f'https://github.com{repo}/releases/{to}'); self.send_header('Content-Length', '0'); self.end_headers()
        def send(data): self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
        def file(name):
            try: send(open(name, 'rb').read())
            except OSError: self.send_error(404)
        safe = r'([A-Za-z0-9_][A-Za-z0-9_.-]*)'
        if host == 'github.com':
            rel = path.removeprefix(repo + '/releases/')
            if rel == 'latest': return go('tag/' + latest())
            if m := re.fullmatch('latest/download/' + safe, rel): return go(f'download/{latest()}/{m[1]}')
            if m := re.fullmatch('tag/' + safe, rel): return send(b'a release\n')
            if m := re.fullmatch(f'download/{safe}/{safe}', rel): return file(f'{www}/releases/{m[1]}/{m[2]}')
        elif host == 'raw.githubusercontent.com' and (m := re.fullmatch(f'{repo}/{safe}/{safe}', path)):
            return file(f'{www}/raw/{m[1]}/{m[2]}')
        self.send_error(404)
    def log_message(self, *a): pass

s = http.server.ThreadingHTTPServer(('127.0.0.1', 443), H)
c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); c.load_cert_chain(cert, key)
s.socket = c.wrap_socket(s.socket, server_side=True)
s.serve_forever()
