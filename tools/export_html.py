"""Arma UN solo archivo .html con todo el portal adentro (pagina, estilos, ECharts y los datos de private/data) para compartir por mail o Drive.

Se abre con doble clic en Chrome o Edge: no necesita servidor, login ni internet. Es una foto de los datos a la fecha de la ultima corrida de etl/build.py.
Sin altas de fondos ni PDF comparativo (eso necesita el servidor); episodios propios se guardan solo en el navegador de quien los crea.

Uso:  python tools/export_html.py   ->  dist/fondos_ieb_AAAA-MM-DD.html
"""
import base64
import gzip
import json
import re
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "private" / "data"
PUB = ROOT / "public"
ECHARTS_URL = "https://cdn.jsdelivr.net/npm/echarts@5.5.1/dist/echarts.min.js"


def echarts_js():
    cache = ROOT / "etl" / "cache" / "echarts-5.5.1.min.js"
    if not cache.exists():
        cache.parent.mkdir(exist_ok=True)
        r = requests.get(ECHARTS_URL, timeout=60)
        r.raise_for_status()
        cache.write_bytes(r.content)
    return cache.read_text(encoding="utf-8")


def main():
    if not (DATA / "funds.json.gz").exists():
        sys.exit("Falta private/data: corre primero  python etl/build.py")
    idx = json.loads(gzip.open(DATA / "funds.json.gz", "rt", encoding="utf-8").read())
    data = {p.relative_to(DATA).as_posix(): base64.b64encode(p.read_bytes()).decode() for p in DATA.rglob("*.gz")}
    mail = sys.argv[sys.argv.index("--alta-mail") + 1] if "--alta-mail" in sys.argv else "nguevara@grupoieb.com.ar"   # a quien le llegan los pedidos de alta (mailto)
    standalone = dict(data=data, episodios=json.loads((PUB / "episodios.json").read_text(encoding="utf-8")), altaMail=mail)

    html = (PUB / "index.html").read_text(encoding="utf-8")
    css = (PUB / "app.css").read_text(encoding="utf-8")
    js = (PUB / "app.js").read_text(encoding="utf-8")
    ech = echarts_js()
    for name, src in (("app.js", js), ("echarts", ech)):
        if "</script" in src.lower():
            sys.exit(f"{name} contiene </script: no se puede incrustar")
    logo = base64.b64encode((PUB / "img" / "logo_ieb_blanco.png").read_bytes()).decode()
    html = html.replace('src="img/logo_ieb_blanco.png"', f'src="data:image/png;base64,{logo}"')
    html = html.replace('<link rel="stylesheet" href="app.css">', f"<style>\n{css}\n</style>")
    html = re.sub(r'<script src="https://cdn\.jsdelivr\.net[^"]*echarts[^"]*"></script>', lambda m: f"<script>{ech}</script>", html)
    html = html.replace('<script src="app.js"></script>',
                        f"<script>window.STANDALONE={json.dumps(standalone, ensure_ascii=False, separators=(',', ':'))};</script>\n<script>\n{js}\n</script>")
    html = html.replace("<title>Fondos IEB</title>", f"<title>Fondos IEB (borrador al {idx['asof']})</title>")
    assert "window.STANDALONE" in html and "app.css" not in html and "cdn.jsdelivr" not in html, "no se reemplazaron todas las referencias externas"

    out = ROOT / "dist" / f"fondos_ieb_{idx['asof']}.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"{out}  ({out.stat().st_size / 1e6:.1f} MB, {len(idx['funds'])} fondos, datos al {idx['asof']})")


if __name__ == "__main__":
    main()
