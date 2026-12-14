"""Genera etl/sesgo_raw.py: ISIN -> Sesgo para las 4 pestañas de la hoja que tienen columna Sesgo (Global EM Bond, EM Local Currency,
EM Corporate Bond y Other Bond). El Sesgo no viene de Morningstar: lo calcularon los scripts de "Mutual Funds/" (em_sesgo.csv, lc_sesgo.csv,
cc_sesgo.csv y other_bond_final.csv) y la hoja es la fuente de verdad. Se toma de esos CSV por ISIN y se VALIDA contra la hoja leida el 2026-11-04.
Uso (desde la carpeta Mutual Funds):  python ../fondos-web/etl/make_sesgo.py
"""
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from universe_raw import RAW  # noqa: E402

MF = HERE.parent.parent / "Mutual Funds"
# Secuencias de la hoja (columna B en el orden de las filas), leidas el 2026-11-04, para validar los CSV.
EM = dict(H="Hard currency (USD)", B="Blend (USD + moneda local)", S="Short duration", F="Frontier", T="Total return / flexible", C="Corporativo / investment grade")
LC = dict(L="Local currency", F="Frontier", B="Blend con USD", T="Total return / flexible")
CC = dict(C="Core", H="High yield", S="Short duration", I="Investment grade", F="Flexible")
SHEET = {
    "Global EM Bond": ("".join(["HHSBBHHHBH", "FHHHBHHHHF", "HHHHTHTHHT", "THSHHBHBHB", "HBBFHSHBHH", "CHHTHFHHHH", "HHSHHFSHBS", "HHHHTSBHSH", "HHHTCHH"]), EM),
    "Global EM Bond Local Currency": ("L" * 3 + "F" + "LL" + "B" + "L" * 6 + "B" + "L" + "T" + "L" * 7 + "T" + "L" * 7 + "B" + "L" * 6 + "B" + "LL", LC),
    "Global EM Corporate Bond": ("CCCCCHSSCCCSCCCIICIFIFCCHCCSCCCHCCC", CC),
}
OB_ORDER = ["Bank loans / floaters", "Cat bonds (ILS)", "Core / aggregate", "Crédito corporativo flexible", "Emergentes", "High yield",
            "Multi-sector / bonos flexibles", "Retorno absoluto", "Subordinados / financieros", "Titulizados / covered"]
OB_FIXED = {"Bank loans / floaters": 5, "Cat bonds (ILS)": 6, "Core / aggregate": 3, "Crédito corporativo flexible": 14,
            "Multi-sector / bonos flexibles": 7, "Retorno absoluto": 4, "Titulizados / covered": 11}


def em_map():
    out = {}
    for c, p in (("em_sesgo.csv", "em_u.pkl"), ("lc_sesgo.csv", "lc_u.pkl"), ("cc_sesgo.csv", "cc_u.pkl")):
        f = pd.read_csv(MF / c).set_index("FundId").Sesgo
        u = pd.read_pickle(MF / p)
        out.update({i: f.get(fid) for i, fid in zip(u.ISIN, u.FundId)})
    return out


def main():
    m = em_map()
    ob = pd.read_csv(MF / "other_bond_final.csv").set_index("ISIN").Sesgo.to_dict()
    sesgo, problems = {}, []
    for tab, (seq, names) in SHEET.items():
        isins = RAW[tab].split()
        assert len(seq) == len(isins), (tab, len(seq), len(isins))
        for i, code in zip(isins, seq):
            got, want = m.get(i), names[code]
            if got != want:
                problems.append((tab, i, got, want))
            sesgo[i] = want            # la hoja manda
    isins = RAW["Other Bond"].split()
    ob_seq = [ob.get(i) for i in isins]
    # Other Bond: orden de la hoja = por Sesgo; se valida que los CSV den los mismos tramos y totales
    runs = []
    for s in ob_seq:
        if runs and runs[-1][0] == s:
            runs[-1][1] += 1
        else:
            runs.append([s, 1])
    print("Other Bond tramos (CSV):", runs)
    assert [r[0] for r in runs] == OB_ORDER, "los tramos de Other Bond no coinciden con el orden de la hoja"
    for k, n in OB_FIXED.items():
        assert dict(runs)[k] == n, (k, dict(runs)[k], n)
    assert sum(dict(runs)[k] for k in ("Emergentes", "High yield", "Subordinados / financieros")) == 74
    sesgo.update({i: s for i, s in zip(isins, ob_seq)})
    print("Discrepancias EM (CSV vs hoja):", problems or "ninguna")
    assert not [i for i in sum((RAW[t].split() for t in list(SHEET) + ["Other Bond"]), []) if not sesgo.get(i)], "ISIN sin sesgo"
    lines = ['"""ISIN -> Sesgo (pestañas con columna Sesgo). Generado por make_sesgo.py y validado contra la hoja el 2026-11-04. No editar a mano."""', "SESGO = {"]
    lines += [f'    "{i}": {s!r},' for i, s in sesgo.items()]
    lines.append("}")
    (HERE / "sesgo_raw.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    from collections import Counter
    print(len(sesgo), "ISIN con sesgo;", {t: dict(Counter(sesgo[i] for i in RAW[t].split())) for t in list(SHEET) + ["Other Bond"]})


if __name__ == "__main__":
    main()
