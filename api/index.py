"""Funcion de Vercel: todas las rutas /api/* entran aca (ver vercel.json). La logica esta en _core.py."""
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(__file__))
import _core  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def _run(self):
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        route = (q.pop("path", [None])[0]) or u.path          # vercel.json pasa la ruta original en ?path=
        n = int(self.headers.get("content-length") or 0)
        status, headers, body = _core.handle(self.command, route, urllib.parse.urlencode(q, doseq=True), dict(self.headers.items()),
                                             self.rfile.read(n) if n else b"")
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_DELETE = _run
