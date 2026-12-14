"""Logica del backend del portal (sin framework): la usan tanto la funcion de Vercel (api/index.py) como el servidor local (dev_server.py).

handle(method, path, query, headers, body) -> (status, headers, body_bytes)

Rutas
  GET  /api/auth/login | /api/auth/callback | /api/auth/logout   login con Google restringido al dominio ALLOWED_DOMAIN
  GET  /api/me                                                    usuario de la sesion (401 si no hay)
  GET  /api/data?f=<archivo>.json.gz                              archivos de private/data/ (solo con sesion)
  GET/POST /api/eventos, DELETE /api/eventos?id=                  episodios de mercado cargados a mano (compartidos; borra el autor o un admin)
  GET/POST /api/altas, POST /api/altas?id= (admin)                pedidos de alta de fondos y su estado

Variables de entorno
  SUPABASE_URL, SUPABASE_ANON_KEY          login con mail y contraseña (Supabase Auth); si estan, reemplaza al login de Google. Las personas habilitadas se manejan en el panel de Supabase
  GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET   (alternativa) cliente OAuth creado en Google Cloud
  SESSION_SECRET                           texto largo al azar para firmar la cookie
  APP_URL                                  p.ej. https://fondos-ieb.vercel.app (para el redirect de Google)
  ALLOWED_DOMAIN                           por defecto grupoieb.com.ar
  ADMINS                                   mails separados por coma (aprueban altas y borran eventos)
  UPSTASH_REDIS_REST_URL / _TOKEN          base de datos de Upstash (integracion de Vercel); sin ellas se usa private/store.json
  DEV=1                                    sin login (solo para correr en la PC)
"""
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.parse
import uuid
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(env_dir) if (env_dir := os.environ.get("DATA_DIR")) else ROOT / "private" / "data"
LOCAL_STORE = Path(os.environ["STORE_PATH"]) if os.environ.get("STORE_PATH") else ROOT / "private" / "store.json"
DOMAIN = os.environ.get("ALLOWED_DOMAIN", "grupoieb.com.ar").lower()
SESSION_DAYS = 7
MS_BASE = "https://lt.morningstar.com/api/rest.svc/klr5zyak8x"


def env(k, d=""):
    return os.environ.get(k, d)


def admins():
    return {x.strip().lower() for x in env("ADMINS").split(",") if x.strip()}


# ---------- sesion ----------
def _sign(payload: bytes) -> str:
    key = env("SESSION_SECRET", "dev-secret").encode()
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def make_cookie(user: dict) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(dict(user, exp=int(time.time()) + SESSION_DAYS * 86400)).encode())
    return f"{payload.decode()}.{_sign(payload)}"


def read_session(headers):
    if env("DEV") == "1":
        return dict(email="dev@" + DOMAIN, name="Desarrollo (sin login)")
    ck = {}
    for part in (headers.get("cookie") or headers.get("Cookie") or "").split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            ck[k] = v
    tok = ck.get("sess")
    if not tok or "." not in tok:
        return None
    payload, sig = tok.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(payload.encode())):
        return None
    try:
        u = json.loads(base64.urlsafe_b64decode(payload.encode()))
    except Exception:   # noqa: BLE001
        return None
    ok_dom = bool(env("SUPABASE_URL")) or str(u.get("email", "")).lower().endswith("@" + DOMAIN)   # con Supabase la lista de personas habilitadas es la de su panel
    return u if u.get("exp", 0) > time.time() and ok_dom else None


def is_admin(u):
    return env("DEV") == "1" or (u or {}).get("email", "").lower() in admins()


# ---------- almacenamiento (Upstash por REST, o archivo local en desarrollo) ----------
def store_get(key, default):
    url, tok = env("UPSTASH_REDIS_REST_URL"), env("UPSTASH_REDIS_REST_TOKEN")
    if url:
        r = requests.get(f"{url}/get/{key}", headers={"Authorization": f"Bearer {tok}"}, timeout=15).json().get("result")
        return json.loads(r) if r else default
    if LOCAL_STORE.exists():
        return json.loads(LOCAL_STORE.read_text(encoding="utf-8")).get(key, default)
    return default


def store_set(key, value):
    url, tok = env("UPSTASH_REDIS_REST_URL"), env("UPSTASH_REDIS_REST_TOKEN")
    if url:
        requests.post(f"{url}/set/{key}", headers={"Authorization": f"Bearer {tok}"}, data=json.dumps(value), timeout=15).raise_for_status()
        return
    d = json.loads(LOCAL_STORE.read_text(encoding="utf-8")) if LOCAL_STORE.exists() else {}
    d[key] = value
    LOCAL_STORE.parent.mkdir(exist_ok=True)
    LOCAL_STORE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------- utilidades ----------
def J(status, obj, headers=None):
    h = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}
    h.update(headers or {})
    return status, h, json.dumps(obj, ensure_ascii=False).encode()


def isin_ok(i):
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", i):
        return False
    total = 0
    for k, ch in enumerate(reversed("".join(str(int(c, 36)) for c in i))):
        d = int(ch)
        if k % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def known_isins(inst=False):
    """ISIN de los fondos del portal; con inst=True suma las clases institucionales (se pueden graficar y salir en el PDF, pero no son altas)."""
    try:
        import gzip
        with gzip.open(DATA / "funds.json.gz", "rt", encoding="utf-8") as f:
            idx = json.load(f)
        out = {x["isin"] for x in idx["funds"]}
        if inst:
            out |= {c["isin"] for cl in (idx.get("inst") or {}).values() for c in cl}
        return out
    except Exception:   # noqa: BLE001
        return set()


def morningstar_lookup(isin):
    """Verifica el ISIN con security_details (el screener de Morningstar devuelve 401 desde 2026-11-17)."""
    try:
        d = requests.get(f"{MS_BASE}/security_details/{isin}", headers={"User-Agent": "Mozilla/5.0"}, timeout=30, params=dict(
            viewId="MFsnapshot", idtype="isin", responseViewFormat="json", languageId="en-GB", currencyId="USD")).json()
        d = d[0] if isinstance(d, list) and d else d
        if not isinstance(d, dict) or not d.get("Id"):
            return None
        cat = next((b for b in (d.get("Benchmark") or []) if b.get("Type") == "Category"), None)   # misma fuente que etl/build.py (meta_from_details)
        return dict(SecId=d["Id"], LegalName=d.get("LegalName") or d.get("Name"), CategoryName=(cat or {}).get("Name"),
                    FundCompanyName=(d.get("ProviderCompany") or {}).get("Name"), Currency=(d.get("Currency") or {}).get("Id"))
    except Exception:   # noqa: BLE001
        return None


def body_json(body):
    try:
        return json.loads(body or b"{}")
    except Exception:   # noqa: BLE001
        return {}


# ---------- rutas ----------
def supabase_login(body):
    """Login con mail y contraseña contra Supabase Auth (las personas se crean/borran en su panel: Authentication > Users)."""
    try:
        b = json.loads(body or b"{}")
    except ValueError:
        return J(400, {"error": "pedido invalido"})
    mail, pwd = str(b.get("email", "")).strip().lower(), str(b.get("password", ""))
    if not mail or not pwd:
        return J(400, {"error": "Escribí tu mail y tu contraseña."})
    try:
        r = requests.post(env("SUPABASE_URL").rstrip("/") + "/auth/v1/token?grant_type=password", json=dict(email=mail, password=pwd),
                          headers={"apikey": env("SUPABASE_ANON_KEY"), "Content-Type": "application/json"}, timeout=20)
    except requests.RequestException:
        return J(502, {"error": "No se pudo conectar con el servicio de ingreso. Probá de nuevo."})
    if r.status_code != 200:
        return J(401, {"error": "Mail o contraseña incorrectos."})
    u = r.json().get("user") or {}
    mail = str(u.get("email") or mail).lower()
    name = (u.get("user_metadata") or {}).get("name") or mail
    ck_val = make_cookie(dict(email=mail, name=name))
    return J(200, {"ok": True}, {"Set-Cookie": f"sess={ck_val}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}"})


def route_auth(path, q, headers, method="GET", body=b""):
    app = env("APP_URL") or "http://localhost:8000"
    if env("SUPABASE_URL") and path == "auth/login":
        return supabase_login(body) if method == "POST" else (302, {"Location": "/login.html"}, b"")
    redirect_uri = app.rstrip("/") + "/api/auth/callback"
    if path == "auth/login":
        state = uuid.uuid4().hex
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(dict(
            client_id=env("GOOGLE_CLIENT_ID"), redirect_uri=redirect_uri, response_type="code", scope="openid email profile",
            hd=DOMAIN, prompt="select_account", state=state))
        return 302, {"Location": url, "Set-Cookie": f"oauth_state={state}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=600"}, b""
    if path == "auth/logout":
        return 302, {"Location": "/", "Set-Cookie": "sess=; Path=/; Max-Age=0"}, b""
    if path == "auth/callback":
        ck = dict(p.strip().split("=", 1) for p in (headers.get("cookie") or "").split(";") if "=" in p)
        code, state = (q.get("code") or [""])[0], (q.get("state") or [""])[0]
        if not code or not state or ck.get("oauth_state") != state:
            return J(400, {"error": "estado de login invalido, volve a intentar"})
        tk = requests.post("https://oauth2.googleapis.com/token", data=dict(
            code=code, client_id=env("GOOGLE_CLIENT_ID"), client_secret=env("GOOGLE_CLIENT_SECRET"),
            redirect_uri=redirect_uri, grant_type="authorization_code"), timeout=20).json()
        if "id_token" not in tk:
            return J(400, {"error": "Google no devolvio el token", "detalle": tk.get("error_description")})
        seg = tk["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)))   # recibido directo del endpoint de Google por TLS
        mail = str(claims.get("email", "")).lower()
        if not claims.get("email_verified") or claims.get("hd", "").lower() != DOMAIN or not mail.endswith("@" + DOMAIN):
            return J(403, {"error": f"Solo cuentas @{DOMAIN}"})
        ck_val = make_cookie(dict(email=mail, name=claims.get("name") or mail))
        return 302, {"Location": "/", "Set-Cookie": f"sess={ck_val}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}"}, b""
    return J(404, {"error": "ruta"})


def route_data(q, user):
    f = (q.get("f") or [""])[0]
    if not re.fullmatch(r"[a-z0-9\-_/]+\.json\.gz", f) or ".." in f:
        return J(400, {"error": "archivo invalido"})
    p = DATA / f
    if not p.exists():
        return J(404, {"error": "no existe"})
    return 200, {"Content-Type": "application/json; charset=utf-8", "Content-Encoding": "gzip",
                 "Cache-Control": "private, max-age=3600"}, p.read_bytes()


def route_eventos(method, q, body, user):
    ev = store_get("eventos", [])
    if method == "GET":
        return J(200, ev)
    if method == "POST":
        b = body_json(body)
        nombre = str(b.get("nombre", "")).strip()[:80]
        d0, d1 = str(b.get("desde", "")), str(b.get("hasta", ""))
        if not nombre or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d0) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) or d1 < d0:
            return J(400, {"error": "hace falta nombre y fechas desde <= hasta (AAAA-MM-DD)"})
        e = dict(id=uuid.uuid4().hex[:10], nombre=nombre, desde=d0, hasta=d1, autor=user["email"], creado=time.strftime("%Y-%m-%d"))
        ev.append(e)
        store_set("eventos", ev)
        return J(201, e)
    if method == "DELETE":
        i = (q.get("id") or [""])[0]
        e = next((x for x in ev if x["id"] == i), None)
        if not e:
            return J(404, {"error": "no existe"})
        if e["autor"] != user["email"] and not is_admin(user):
            return J(403, {"error": "solo el autor o un admin puede borrarlo"})
        store_set("eventos", [x for x in ev if x["id"] != i])
        return J(200, {"ok": True})
    return J(405, {"error": "metodo"})


def route_guardados(method, q, body, user):
    """Selecciones de fondos que cada usuario guarda con un nombre (por usuario: otros no las ven). {nombre: {isins: [...], creado: AAAA-MM-DD}}"""
    key = "guardados:" + hashlib.sha1(user["email"].lower().encode()).hexdigest()[:16]
    g = store_get(key, {})
    if method == "GET":
        return J(200, g)
    if method == "POST":
        b = body_json(body)
        nombre = re.sub(r"\s+", " ", str(b.get("nombre", ""))).strip()[:60]
        isins = [str(i).strip().upper() for i in (b.get("isins") or [])][:50]
        if not nombre or not isins or not all(isin_ok(i) for i in isins):
            return J(400, {"error": "hace falta un nombre y al menos un fondo (ISIN valido)"})
        if nombre not in g and len(g) >= 100:
            return J(400, {"error": "maximo 100 selecciones guardadas"})
        g[nombre] = dict(isins=list(dict.fromkeys(isins)), creado=time.strftime("%Y-%m-%d"))
        store_set(key, g)
        return J(200, g)
    if method == "DELETE":
        nombre = (q.get("nombre") or [""])[0]
        if nombre not in g:
            return J(404, {"error": "no existe"})
        del g[nombre]
        store_set(key, g)
        return J(200, g)
    return J(405, {"error": "metodo"})


def route_altas(method, q, body, user):
    altas = store_get("altas", [])
    if method == "GET":
        return J(200, altas if is_admin(user) else [a for a in altas if a["usuario"] == user["email"]])
    if method == "POST" and not (q.get("id") or [""])[0]:
        b = body_json(body)
        texto = re.sub(r"\s+", " ", str(b.get("isin", ""))).strip()
        isin = texto.upper().replace(" ", "")
        motivo = str(b.get("motivo", "")).strip()[:300]
        if len(texto) < 3:
            return J(400, {"error": "Escribí el ISIN o el nombre del fondo"})
        if not re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9]{10}", isin):
            # pedido por nombre: no se puede verificar solo; queda en la cola para que el administrador busque el ISIN
            nombre = texto[:120]
            if any(a["isin"] == "" and a["nombre"].lower() == nombre.lower() and a["estado"] == "pendiente" for a in altas):
                return J(409, {"error": "Ya hay un pedido pendiente con ese nombre"})
            a = dict(id=uuid.uuid4().hex[:10], isin="", nombre=nombre, categoria="", gestora="", moneda="", motivo=motivo, usuario=user["email"],
                     fecha=time.strftime("%Y-%m-%d"), estado="pendiente", respuesta="", verificado=False)
            altas.append(a)
            store_set("altas", altas)
            return J(201, a)
        if not isin_ok(isin):
            return J(400, {"error": "El ISIN no es valido (12 caracteres con digito verificador)"})
        if isin in known_isins():
            return J(409, {"error": "Ese fondo ya esta en el portal"})
        if any(a["isin"] == isin and a["estado"] == "pendiente" for a in altas):
            return J(409, {"error": "Ya hay un pedido pendiente para ese ISIN"})
        ms = morningstar_lookup(isin)
        if not ms:
            return J(404, {"error": "Morningstar no encontro ese ISIN"})
        a = dict(id=uuid.uuid4().hex[:10], isin=isin, nombre=ms.get("LegalName"), categoria=ms.get("CategoryName"), gestora=ms.get("FundCompanyName"),
                 moneda=ms.get("Currency"), motivo=motivo, usuario=user["email"], fecha=time.strftime("%Y-%m-%d"),
                 estado="pendiente", respuesta="", verificado=True)
        altas.append(a)
        store_set("altas", altas)
        return J(201, a)
    if method == "POST":   # admin: cambiar estado
        if not is_admin(user):
            return J(403, {"error": "solo admin"})
        b, i = body_json(body), (q.get("id") or [""])[0]
        a = next((x for x in altas if x["id"] == i), None)
        if not a or b.get("estado") not in ("pendiente", "agregado", "rechazado"):
            return J(400, {"error": "pedido o estado invalido"})
        a["estado"], a["respuesta"] = b["estado"], str(b.get("respuesta", ""))[:300]
        store_set("altas", altas)
        return J(200, a)
    return J(405, {"error": "metodo"})


def route_report(q, user):
    """PDF de comparacion: el mismo informe de 18+ paginas del notebook Fund Comparator (report/fund_report.py), para los ISIN elegidos."""
    isins = [i.strip().upper() for i in (q.get("isins") or [""])[0].split(",") if i.strip()]
    bm = (q.get("bm") or [""])[0] or None
    known = known_isins(inst=True)
    if not isins or len(isins) > 10 or any(i not in known for i in isins):
        return J(400, {"error": "Elegí entre 1 y 10 fondos del portal"})
    if bm and not re.fullmatch(r"[A-Za-z0-9]{8,14}", bm):
        return J(400, {"error": "benchmark invalido"})
    sys.path.insert(0, str(ROOT / "report"))
    import fund_report   # pesado (pandas, matplotlib): se importa solo cuando se pide un PDF
    try:
        pdf, _log = fund_report.generate_pdf(isins, bm)
    except Exception as e:   # noqa: BLE001
        return J(500, {"error": f"No se pudo generar el PDF: {e}"[:400]})
    name = f"Comparacion_fondos_{time.strftime('%Y-%m-%d')}.pdf"
    return 200, {"Content-Type": "application/pdf", "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}, pdf


def handle(method, path, query, headers, body=b""):
    path = path.strip("/")
    if path.startswith("api/"):
        path = path[4:]
    q = {k: v for k, v in urllib.parse.parse_qs(query or "").items()}
    headers = {k.lower(): v for k, v in headers.items()}
    if path.startswith("auth/"):
        return route_auth(path, q, headers, method, body)
    user = read_session(headers)
    if not user:
        return J(401, {"error": "login requerido", "login": "/api/auth/login"})
    if path == "me":
        return J(200, dict(email=user["email"], name=user.get("name"), admin=is_admin(user)))
    if path == "data":
        return route_data(q, user)
    if path == "report":
        return route_report(q, user)
    if path == "eventos":
        return route_eventos(method, q, body, user)
    if path == "altas":
        return route_altas(method, q, body, user)
    if path == "guardados":
        return route_guardados(method, q, body, user)
    return J(404, {"error": "ruta"})
