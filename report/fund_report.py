"""Genera el PDF del Fund Comparator (el del notebook) para una lista de ISIN, sin pantalla.

Ejecuta las celdas de report/fc_cells.json en un espacio de nombres propio, con los ISIN y el benchmark ya cargados (nunca pide nada por consola).
Uso desde codigo:  pdf_bytes, log = generate_pdf(["LU0926439562", "IE00B11XYX59"], bm_id=None)
Uso por consola:   python report/fund_report.py LU0926439562 IE00B11XYX59 [--bm F00001272J]
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import types
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")
os.environ.setdefault("MPLCONFIGDIR", os.path.join(tempfile.gettempdir(), "mplconfig"))

HERE = Path(__file__).resolve().parent
_LOCK = threading.Lock()   # matplotlib no es seguro entre hilos: un informe por vez


def _stub_ipython():
    """El notebook importa IPython.display.display; en el servidor no hace falta (no se muestra nada)."""
    try:
        import IPython.display  # noqa: F401
    except ImportError:
        pkg, mod = types.ModuleType("IPython"), types.ModuleType("IPython.display")
        mod.display = lambda *a, **k: None
        pkg.display = mod
        sys.modules["IPython"], sys.modules["IPython.display"] = pkg, mod


def generate_pdf(isins, bm_id=None):
    """Devuelve (bytes del PDF, texto de consola del notebook). Levanta RuntimeError si no se pudo armar."""
    _stub_ipython()
    cells = json.loads((HERE / "fc_cells.json").read_text(encoding="utf-8"))
    out = io.StringIO()
    with _LOCK, tempfile.TemporaryDirectory() as td:
        ns = {"__name__": "fund_comparator"}
        try:
            with contextlib.redirect_stdout(out):
                exec(compile(cells[0], "<parametros>", "exec"), ns)   # parametros del notebook
                ns.update(ISINS=list(isins), BENCHMARK_ID=bm_id, SHOW_PAGES=False, OUT_DIR=Path(td))
                if os.environ.get("FRED_KEY"):
                    ns["FRED_KEY"] = os.environ["FRED_KEY"]
                for k, src in enumerate(cells[1:], start=1):
                    exec(compile(src, f"<celda {k}>", "exec"), ns)
        except SystemExit as e:
            raise RuntimeError(f"El comparador no pudo armar el informe: {e}") from None
        finally:
            try:
                import matplotlib.pyplot as plt
                plt.close("all")
            except Exception:   # noqa: BLE001
                pass
        pdfs = list(Path(td).glob("*.pdf"))
        if not pdfs:
            raise RuntimeError("El comparador no genero el PDF:\n" + out.getvalue()[-800:])
        return pdfs[0].read_bytes(), out.getvalue()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    bm = sys.argv[sys.argv.index("--bm") + 1] if "--bm" in sys.argv else None
    if bm in args:
        args.remove(bm)
    pdf, log = generate_pdf(args, bm)
    dest = Path.cwd() / "comparacion_prueba.pdf"
    dest.write_bytes(pdf)
    print(log[-1500:])
    print("PDF:", dest, f"({len(pdf) / 1e6:.1f} MB)")
