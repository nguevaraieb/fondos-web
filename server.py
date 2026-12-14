"""Servidor de produccion del portal (Render u otro hosting con Python): sirve public/, delega /api/* en api/_core.py y se actualiza solo.

Uso:  python server.py      (escucha en $PORT, por defecto 8000)

Actualizacion de precios: corre etl/build.py en un proceso aparte, sobre una copia (DATA_DIR + ".nuevo"), y al terminar la cambia por la carpeta vigente,
asi nadie ve datos a medio escribir. La dispara (1) un administrador con el boton "Actualizar precios", (2) el horario automatico (dias habiles, 04:00 de Argentina)
y (3) el arranque, si todavia no hay datos.

Variables: las de api/_core.py (login, sesion, admins, Upstash) mas
  DATA_DIR      carpeta de los datos (en Render: /data/datos, sobre el disco persistente)
  STORE_PATH    archivo de pedidos/episodios/guardados cuando no hay Upstash (en Render: /data/store.json)
  AUTO_HORA_UTC hora UTC de la actualizacion automatica (por defecto 7 = 04:00 Argentina); AUTO=0 la apaga
"""
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "api"))
import _core  # noqa: E402

PUBLIC = ROOT / "public"
DATA = _core.DATA
NUEVO = Path(str(DATA) + ".nuevo")
VIEJO = Path(str(DATA) + ".viejo")
LOG = DATA.parent / "ultima_corrida.log"

_lock = threading.Lock()
ESTADO = {"corriendo": False, "inicio": None, "fin": None, "ok": None, "motivo": None, "quien": None}


def datos_ok():
    return (DATA / "funds.json.gz").exists()


def _correr(quien):
    ESTADO.update(corriendo=True, inicio=time.strftime("%Y-%m-%d %H:%M:%S"), fin=None, ok=None, motivo=None, quien=quien)
    try:
        for d in (NUEVO, VIEJO):
            shutil.rmtree(d, ignore_errors=True)
        if DATA.exists():
            shutil.copytree(DATA, NUEVO)   # el ETL arrastra de la corrida anterior lo que Morningstar ya no entrega
        NUEVO.mkdir(parents=True, exist_ok=True)
        LOG.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, DATA_DIR=str(NUEVO), PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        with open(LOG, "w", encoding="utf-8") as lf:
            rc = subprocess.run([sys.executable, str(ROOT / "etl" / "build.py")], cwd=str(ROOT), env=env, stdout=lf, stderr=subprocess.STDOUT).returncode
        if rc != 0 or not (NUEVO / "funds.json.gz").exists():
            raise RuntimeError(f"el ETL termino con codigo {rc} (ver {LOG.name})")
        if DATA.exists():
            os.replace(DATA, VIEJO)
        os.replace(NUEVO, DATA)
        shutil.rmtree(VIEJO, ignore_errors=True)
        ESTADO.update(ok=True)
    except Exception as e:   # noqa: BLE001
        shutil.rmtree(NUEVO, ignore_errors=True)
        ESTADO.update(ok=False, motivo=str(e)[:300])
    finally:
        ESTADO.update(corriendo=False, fin=time.strftime("%Y-%m-%d %H:%M:%S"))


def lanzar(quien):
    """Arranca una actualizacion en segundo plano; False si ya hay una corriendo."""
    with _lock:
        if ESTADO["corriendo"]:
            return False
        ESTADO["corriendo"] = True
    threading.Thread(target=_correr, args=(quien,), daemon=True).start()
    return True


def _planificador():
    hora = int(os.environ.get("AUTO_HORA_UTC", "7"))
    if not datos_ok():
        lanzar("arranque (sin datos)")
    ultimo = time.strftime("%Y-%m-%d") if datos_ok() else None
    while True:
        time.sleep(60)
        t = time.gmtime()
        hoy = time.strftime("%Y-%m-%d", t)
        if t.tm_hour >= hora and hoy != ultimo and t.tm_wday in (1, 2, 3, 4, 5):   # martes a sabado UTC = cierre de lunes a viernes
            ultimo = hoy
            lanzar("horario automatico")


def api_actualizar(method, headers):
    user = _core.read_session({k.lower(): v for k, v in headers.items()})
    if not user:
        return _core.J(401, {"error": "login requerido", "login": "/api/auth/login"})
    if method == "POST":
        if not _core.is_admin(user):
            return _core.J(403, {"error": "Solo un administrador puede actualizar los precios."})
        return _core.J(202 if lanzar(user["email"]) else 409, dict(ESTADO, admin=True))
    return _core.J(200, dict(ESTADO, admin=_core.is_admin(user), hay_datos=datos_ok()))


class H(BaseHTTPRequestHandler):
    def _go(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/salud":
            status, headers, body = 200, {"Content-Type": "text/plain"}, b"ok"
        elif u.path == "/api/actualizar":
            status, headers, body = api_actualizar(self.command, dict(self.headers.items()))
        elif u.path.startswith("/api/"):
            n = int(self.headers.get("content-length") or 0)
            status, headers, body = _core.handle(self.command, u.path, u.query, dict(self.headers.items()), self.rfile.read(n) if n else b"")
        else:
            p = (PUBLIC / (u.path.lstrip("/") or "index.html")).resolve()
            if PUBLIC not in p.parents and p != PUBLIC:
                p = PUBLIC / "index.html"
            if not p.is_file():
                status, headers, body = 404, {"Content-Type": "text/plain"}, b"no existe"
            else:
                status, headers, body = 200, {"Content-Type": mimetypes.guess_type(p.name)[0] or "application/octet-stream", "Cache-Control": "no-cache"}, p.read_bytes()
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
    if os.environ.get("AUTO", "1") != "0":
        threading.Thread(target=_planificador, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    print(f"Portal de fondos en el puerto {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
