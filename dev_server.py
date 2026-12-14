"""Servidor local para probar el portal en tu PC, sin Node ni Vercel:  python dev_server.py  ->  http://localhost:8000
Sirve public/ y delega /api/* en api/_core.py con DEV=1 (sin login de Google). Los pedidos de alta y eventos se guardan en private/store.json."""
import mimetypes
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("DEV", "1")
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "api"))
import _core  # noqa: E402


class H(BaseHTTPRequestHandler):
    def _go(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path.startswith("/api/"):
            n = int(self.headers.get("content-length") or 0)
            status, headers, body = _core.handle(self.command, u.path, u.query, dict(self.headers.items()), self.rfile.read(n) if n else b"")
        else:
            p = (ROOT / "public" / (u.path.lstrip("/") or "index.html")).resolve()
            if ROOT / "public" not in p.parents and p != ROOT / "public":
                p = ROOT / "public" / "index.html"
            if not p.exists():
                status, headers, body = 404, {"Content-Type": "text/plain"}, b"no existe"
            else:
                status, headers, body = 200, {"Content-Type": mimetypes.guess_type(p.name)[0] or "application/octet-stream", "Cache-Control": "no-store"}, p.read_bytes()
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_DELETE = _go

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("Portal de fondos en http://localhost:8000  (Ctrl+C para cortar)")
    ThreadingHTTPServer(("127.0.0.1", 8000), H).serve_forever()
