"""Genera etl/inst_raw.py: por cada fondo del universo, los ISIN candidatos a clase institucional (otras clases del mismo fondo).

Fuente: los *_clases.csv de ../Mutual Funds (listado de clases de cada categoria, bajado con el screener antes del 401 del 16-nov-2026).
Un fondo = el mismo FundName en el mismo CSV que la clase elegida. Una clase es institucional si:
  - su minimo inicial es >= USD 100.000 (el CSV trae muchas con minimo vacio o 0: ver el codigo de clase), o
  - el CSV la marco 'institucional' / 'minimo' (lectura de prospecto), o
  - su nombre trae un codigo de clase institucional (Institutional, I, I2, IC, CI, IA, Z, Z2, S, S2...), despues de la marca del fondo.
  Es una heuristica: cada clase se muestra en la web con su minimo y su gasto para que el asesor la juzgue.
Nunca lo son: 'clean', 'honorarios', 'retail_retro' (retail), 'cerrada', ni la clase ya elegida.
Despues, build.py descarta las que no cotizan en USD y las que no tienen serie.

Uso:  python tools/make_inst.py
"""
import glob
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT.parent / "Mutual Funds"
sys.path.insert(0, str(ROOT / "etl"))
from universe_raw import RAW  # noqa: E402

uni = {i for s in RAW.values() for i in s.split()}
alt = ROOT / "etl" / "altas_aprobadas.csv"
if alt.exists():
    uni |= set(pd.read_csv(alt)["isin"].astype(str).str.strip().str.upper())

frames = []
for f in sorted(glob.glob(str(SRC / "*_clases.csv"))):
    if "evaluacion" in f:
        continue
    d = pd.read_csv(f)
    if "FundName" not in d.columns:   # money_markets_clases.csv es otro formato (usd_money_market_clases.csv lo reemplaza)
        continue
    if "Tipo" not in d.columns:
        d["Tipo"] = None
    d["src"] = Path(f).name
    for col in ("DistributionFee", "OngoingCharge"):
        if col not in d.columns:
            d[col] = None
    frames.append(d[["src", "FundName", "LegalName", "ISIN", "Tipo", "InitialPurchase", "InceptionDate", "DistributionFee", "OngoingCharge"]])
A = pd.concat(frames, ignore_index=True).drop_duplicates(["src", "ISIN"])

NEVER = {"clean", "honorarios", "retail_retro", "cerrada"}


CODES = {"I", "I2", "I3", "IC", "CI", "IA", "IU", "IX", "SI", "Z", "Z2", "ZC", "S", "S2", "S3", "INSTITUTIONAL", "INST", "INSTL", "INSTITUCIONAL"}


def has_code(name):
    n = re.sub(r"S&P|U\.S\.?|(?<![A-Za-z])US(?![A-Za-z])", " ", str(name), flags=re.I)
    toks = [t for t in re.split(r"[^A-Za-z0-9]+", n) if t]
    return any(t.upper() in CODES for t in toks[2:])   # los dos primeros tokens son la marca (Robeco, Jupiter...)


NON_USD = {"EUR", "GBP", "CHF", "JPY", "SEK", "NOK", "DKK", "CAD", "AUD", "NZD", "SGD", "HKD", "CNH", "RMB", "PLN", "CZK", "HUF", "ILS", "ZAR", "BRL", "MXN"}


def non_usd(name):
    """Clase que no cotiza en USD segun su nombre (Morningstar devuelve 'USD' en el campo moneda de security_details aunque la clase sea EUR, asi que no sirve para filtrar)."""
    n = str(name)
    toks = {t.upper() for t in re.split(r"[^A-Za-z0-9]+", n) if t}
    if "USD" in toks or "$" in n or "US$" in n:
        return False
    return bool(toks & NON_USD) or "€" in n or "£" in n


# Segunda pasada (solo fondos que quedaron sin clase institucional): codigos propios de cada gestora (Nordea BI/HBI/BC, MFS I1/IS1/ISM1/Z1, Schroders C...).
CODE2 = re.compile(r"^(H?B?I|IS|ISM|IF|IC|CI|C|Z|ZS|ZC|S|X)[0-9]*$", re.I)
# Altas manuales por pedido del usuario: {clase elegida: [clases institucionales]} (cuando la clase elegida no esta en ningun CSV).
EXTRA = {"LU3153038263": ["LU0840159387"],   # Storm Bond Fund: clase I (2026-11-27)
         "LU2458359572": ["LU2219663098"]}   # AZ Bond Frontier Markets Debt: I-USD (cuelga de AZ Fund 3; minimo USD 1.000.000) (2026-11-27)


def has_code2(name):
    n = re.sub(r"S&P|U\.S\.?|(?<![A-Za-z])US(?![A-Za-z])", " ", str(name), flags=re.I)
    toks = [t for t in re.split(r"[^A-Za-z0-9]+", n) if t]
    return any(CODE2.match(t) for t in toks[2:])


def trailer(r):
    """True si la clase reparte comision de distribucion (trailer): no es institucional."""
    return pd.notna(r.DistributionFee) and float(r.DistributionFee) > 0


def is_inst2(r):
    return not (r.Tipo in NEVER or non_usd(r.LegalName) or trailer(r)) and has_code2(r.LegalName)


def is_inst(r):
    if r.Tipo in NEVER or non_usd(r.LegalName) or trailer(r):
        return False
    if r.Tipo in ("institucional", "minimo"):
        return True
    if pd.notna(r.InitialPurchase) and r.InitialPurchase >= 100_000:
        return True
    return has_code(r.LegalName)


out, sin = {}, []
for isin in sorted(uni):
    rows = A[A.ISIN == isin]
    cand = {}
    if rows.empty:
        sin.append(isin)
        for e in EXTRA.get(isin, []):
            out[isin] = [e]
        continue
    for _, r in rows.iterrows():
        sib = A[(A.src == r.src) & (A.FundName == r.FundName) & (A.ISIN != isin) & (~A.ISIN.isin(uni))]
        for _, c in sib.iterrows():
            if is_inst(c) and re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", str(c.ISIN)):
                cand[c.ISIN] = None
    if not cand:   # segunda pasada: codigos de clase propios de la gestora, sin trailer
        for _, r in rows.iterrows():
            sib = A[(A.src == r.src) & (A.FundName == r.FundName) & (A.ISIN != isin) & (~A.ISIN.isin(uni))]
            for _, c in sib.iterrows():
                if is_inst2(c) and re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", str(c.ISIN)):
                    cand[c.ISIN] = None
    for e in EXTRA.get(isin, []):
        cand[e] = None
    if cand:
        out[isin] = list(cand)

n = sum(len(v) for v in out.values())
lines = ['"""Candidatos a clase institucional por fondo (generado por tools/make_inst.py; no editar a mano)."""', "INST = {"]
for k, v in out.items():
    lines.append(f'    "{k}": "{" ".join(v)}",')
lines.append("}")
(ROOT / "etl" / "inst_raw.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"{len(out)} fondos con candidatos, {n} clases; sin fila en ningun CSV: {sin}")
