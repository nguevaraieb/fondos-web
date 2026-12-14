"""Copia las celdas de codigo de "Fund Comparator_MS Style/Fund Comparator.ipynb" a report/fc_cells.json.
El PDF del portal se genera ejecutando ese mismo codigo (fund_report.py): asi el informe web es identico al del notebook.
Si cambias el notebook, volve a correr este script:  python report/sync_from_notebook.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NB = HERE.parent.parent / "Fund Comparator_MS Style" / "Fund Comparator.ipynb"


def main():
    nb = json.loads(NB.read_text(encoding="utf-8"))
    cells = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
    (HERE / "fc_cells.json").write_text(json.dumps(cells, ensure_ascii=False), encoding="utf-8")
    print(f"{len(cells)} celdas de codigo copiadas de {NB.name}")


if __name__ == "__main__":
    sys.exit(main())
