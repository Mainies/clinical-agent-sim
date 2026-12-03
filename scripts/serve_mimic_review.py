"""Serve a reviewer-only cohort artifact on localhost, separately from the EHR.

No model connection, mutations, arbitrary file access, or candidate tools.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


def handler(root):
    root=Path(root).resolve()
    manifest=json.loads((root/'manifest.private.json').read_text())
    allowed={'/':root/'review.private.html','/review.private.html':root/'review.private.html'}
    allowed['/capability-review.private.html']=root/'capability-review.private.html'
    for case in manifest['cases']:
        identity=case['id']
        if not re.fullmatch(r'case-[0-9]+',identity): raise ValueError('Invalid case ID')
        for name in ('visible.json','private/trajectory.json','private/trajectory.html'):
            relative=f'{identity}/{name}'
            allowed['/'+relative]=root/relative
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_): pass
        def do_GET(self):
            port=self.server.server_address[1]
            if self.headers.get('Host') not in {f'127.0.0.1:{port}',f'localhost:{port}'}:
                self.send_error(403); return
            origin=self.headers.get('Origin')
            if origin and origin not in {f'http://127.0.0.1:{port}',f'http://localhost:{port}'}:
                self.send_error(403); return
            path=allowed.get(urlsplit(self.path).path)
            if path is None or not path.is_file() or root not in path.resolve().parents:
                self.send_error(404);return
            body=path.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type','text/html; charset=utf-8' if path.suffix=='.html' else 'application/json')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers();self.wfile.write(body)
    return Handler


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('cohort',type=Path);p.add_argument('--port',type=int,default=8092)
    args=p.parse_args()
    server=ThreadingHTTPServer(('127.0.0.1',args.port),handler(args.cohort))
    print(f'Private cohort review: http://127.0.0.1:{args.port}',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
