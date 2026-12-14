"""ETL del portal de fondos: baja de Morningstar la ficha, el NAV diario (USD) y el benchmark de cada fondo del universo
(universe_raw.py + altas aprobadas en altas_aprobadas.csv), calcula las metricas y escribe todo en private/data/ (JSON comprimido).

Uso:  python etl/build.py                (todo el universo, ~10-15 min)
      python etl/build.py --limit 12     (prueba rapida)
      python etl/build.py --refresh      (ignora el cache local de etl/cache/)

Reglas heredadas del Fund Comparator (ver su notebook):
- NAV diario en USD; clase acumulativa -> timeseries_price; distributiva -> timeseries_cumulativereturn (retorno total reinvertido).
- Solo dias habiles (el indice de categoria trae fines de semana y diluye la volatilidad).
- Feriados distintos entre fondos: se arrastra el ultimo NAV a lo sumo 5 dias.
- Fecha comun de corte (`asof`): la ultima fecha para la que al menos el 75% de los fondos tiene NAV (ASOF_MIN; el resto arrastra su ultimo NAV, `n_lag`). Un fondo con NAV mas viejo que asof - 5 dias
  queda marcado como atrasado y no entra en los rankings.
"""
import argparse
import csv
import gzip
import json
import os
import pickle
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sesgo_raw import SESGO  # noqa: E402
from sesgo_ei import SESGO_EI  # noqa: E402
from sesgo_lcb import SESGO_LCB  # noqa: E402
from sesgo_flex import SESGO_FLEX  # noqa: E402
from tilt_lcb import TILT_LCB  # noqa: E402
from sesgo_lcg import SESGO_LCG, TILT_LCG  # noqa: E402
from sesgo_lvg import SESGO_LVG, TILT_LVG  # noqa: E402
from sesgo_emeq import SESGO_EMEQ, TILT_EMEQ  # noqa: E402
from inst_raw import INST  # noqa: E402
from universe_raw import RAW  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = Path(os.environ["DATA_DIR"]) if os.environ.get("DATA_DIR") else ROOT / "private" / "data"
CACHE = HERE / "cache"

KEY = "klr5zyak8x"   # key publica de la web de Morningstar (la misma de Mutual Funds/morningstar_isins.py)
BASE = f"https://lt.morningstar.com/api/rest.svc/{KEY}"
HDR = {"User-Agent": "Mozilla/5.0"}
CAL_START = "2013-01-01"   # cubre el episodio mas viejo (taper tantrum, mayo 2013)
STALE_DAYS = 5
ASOF_MIN = 0.75   # fraccion minima de fondos con NAV en la fecha de corte
STALE_META = 45   # dias: pasado ese plazo, el patrimonio y la duracion que arrastra la corrida degradada se reemplazan por los de security_details
FIELDS = ["SecId", "FundName", "LegalName", "ISIN", "CategoryName", "CategoryId", "Currency", "Distribution", "FundTNAV", "InceptionDate",
          "Domicile", "FundCompanyName", "OngoingCharge", "ManagementFee", "PerformanceFee", "MaxFrontEndLoad", "InitialPurchase",
          "StarRatingM255", "PrimaryBenchmarkId", "EffectiveDuration", "Yield_M12", "PortfolioDate", "FundId"]
# Indices de referencia (SecId verificados en el Fund Comparator, 2026-10-20): retorno total en USD.
REFERENCIAS = {
    "S&P 500": "FOUSA08937", "MSCI World": "XIUSA000PM", "MSCI ACWI": "XIUSA04EXL", "MSCI EM": "XIUSA04F2T",
    "Bloomberg US Agg": "XIUSA000MC", "Bloomberg Global Agg": "XIUSA000CU", "JPM EMBI Global Div.": "FOUSA06D0U",
    # Letra del Tesoro a 3 meses, retorno total en USD (indice ICE BofA US 3M Trsy Bill; ya lo usan como benchmark varios fondos del universo; ~1,7% anual en 10 años, 2026-11-27)
    "T-Bill 3M (retorno total)": "XIUSA04CX8",
}
BOILER = r"\b(International Selection Fund|Selection Fund|Investment Funds?|Strategic Funds?|Funds? plc|SICAV|ICAV|UCITS)\b"
NOISE = {"ACC", "ACC.", "ACCUMULATION", "ACCUMULATING", "CLASS", "SHARES", "SHARE", "CAPITALISATION", "CAP", "USD", "US$", "$"}


def get(url, params, tries=6, timeout=90):
    """GET con reintentos. Morningstar responde 403/429 cuando se le pide muy rapido: espera progresiva (4, 8, 12... s)."""
    last = None
    for k in range(tries):
        try:
            r = requests.get(url, params=params, headers=HDR, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as e:   # noqa: BLE001
            last = e
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code == 401:   # no autorizado no es transitorio: reintentar solo hace perder tiempo (el 16-nov costo 2,4 h sin bajar nada)
                raise
            time.sleep(4 * (k + 1) if code in (403, 429, 500, 502, 503) else 1.5 * (k + 1))
    raise last


SCREENER_DOWN = False   # se activa si el screener de Morningstar devuelve 401 (desde el 16-nov-2026); security_details y timeseries siguen andando
_PREV = None


_PREV_GEN = None


def prev_funds():
    """Fondos de la corrida anterior (private/data/funds.json.gz), por ISIN. Se lee una sola vez, antes de que esta corrida lo sobrescriba."""
    global _PREV, _PREV_GEN
    if _PREV is None:
        try:
            idx = json.load(gzip.open(OUT / "funds.json.gz", "rt", encoding="utf-8"))
            _PREV = {f["isin"]: f for f in idx["funds"]}
            _PREV_GEN = (idx.get("generated") or "")[:10]
        except Exception:   # noqa: BLE001
            _PREV, _PREV_GEN = {}, None
    return _PREV


def prev_meta(isin):
    """Datos estaticos del fondo (comisiones, categoria, patrimonio, estrellas...) tal como los dejo la corrida anterior, con la forma de una fila del screener."""
    f = prev_funds().get(isin)
    if not f:
        return None
    if not f.get("ms_date") and f.get("meta_src") == "details" and prev_funds():   # fondo que nunca paso por el screener: su patrimonio/duracion previos son sustitutos, no se arrastran
        f = dict(f, aum=None, duration=None, dist=None)   # la distribucion se vuelve a medir en la serie
    return dict(SecId=f["secid"], ISIN=isin, LegalName=f["legal"], CategoryName=f["cat"], FundCompanyName=f["cia"], Domicile=f["dom"],
                Distribution=f["dist"], FundTNAV=f["aum"], OngoingCharge=f["ongoing"], ManagementFee=f["mgmt"], PerformanceFee=f["perf"],
                InitialPurchase=f["minimo"], StarRatingM255=f["stars"], InceptionDate=f["inception"], Yield_M12=f["yield_"],
                EffectiveDuration=f["duration"], PortfolioDate=f["port_date"], FundId=None, _prev=True,
                _ms_date=(f.get("ms_date") or (None if f.get("meta_src") == "details" else (prev_funds() and _PREV_GEN))))


def meta_from_details(m, det):
    """Con el screener caido: refresca desde security_details lo que ese endpoint trae (comisiones, estrellas, categoria, minimo, yield, fecha de
    cartera, compania...). Quedan de la corrida anterior solo el patrimonio TOTAL del fondo (details da el de la clase), la distribucion y la duracion
    efectiva, que details no entrega. Verificado el 2026-11-17 contra Man Dynamic Income: coincide con lo que dio el screener el 12-nov."""
    m = dict(m)
    if not det:
        return m
    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None
    cat = next((b for b in (det.get("Benchmark") or []) if b.get("Type") == "Category"), None)
    star = next((r.get("RatingValue") for r in (det.get("RiskAndRating") or []) if r.get("TimePeriod") == "M255"), None)
    init = ((det.get("PurchaseDetails") or [{}])[0].get("InitialInvestment") or {}).get("Value")
    yh = det.get("YieldHistory") or {}
    pdt = ((det.get("Portfolios") or [{}])[0].get("Date") or "")[:10]
    upd = dict(LegalName=det.get("LegalName"), Domicile=det.get("Domicile"), InceptionDate=det.get("InceptionDate"),
               OngoingCharge=num(det.get("OngoingCharge")), ManagementFee=num(det.get("ManagementFee")), PerformanceFee=num(det.get("PerformanceFee")),
               InitialPurchase=init, StarRatingM255=star,
               Yield_M12=num(yh.get("Value")) if yh.get("Type") == "52" else None, PortfolioDate=pdt or None,
               CategoryName=cat.get("Name") if cat else None, CategoryId=cat.get("Id") if cat else None,
               FundCompanyName=(det.get("ProviderCompany") or {}).get("Name"))
    if m.get("CategoryName"):   # la categoria de la corrida anterior coincide con la hoja; Morningstar renombro alguna (Sector Equity Ecology -> Thematic Equity Ecology) y partiria el subgrupo
        upd.pop("CategoryName"), upd.pop("CategoryId")
    m["CategoryNameMS"] = cat.get("Name") if cat else None
    m.update({k: v for k, v in upd.items() if v is not None})
    # Datos que details no entrega: se arrastran de la corrida anterior mientras tengan <= STALE_META dias; si son mas viejos o no existen se usan
    # sustitutos de details (patrimonio de cartera solo si viene en USD; duracion modificada
    # vs efectiva: mediana de diferencia 0,10 anios, 86% dentro de 0,5).
    port = (det.get("Portfolios") or [{}])[0]
    age = (pd.Timestamp.today().normalize() - pd.Timestamp(m["_ms_date"])).days if m.get("_ms_date") else 10**6
    proxy = []
    if age > STALE_META:   # solo dato viejo o fondo nuevo: si Morningstar nunca tuvo patrimonio, no se inventa
        tmv = next((x.get("Value") for x in (port.get("TotalMarketValues") or []) if x.get("SalePosition") == "N" and x.get("CurrencyId") == "USD"), None)   # viene en la moneda base del fondo (NOK/EUR/GBP en ~18%): solo USD sirve, sin conversion
        if tmv:
            m["FundTNAV"] = tmv
            proxy.append("patrimonio")
    if age > STALE_META:   # idem duracion: un None fresco significa que Morningstar no la tiene
        md = (port.get("BondStatistics") or {}).get("ModifiedDuration")
        if md:
            m["EffectiveDuration"] = md
            proxy.append("duracion")
    m["_proxy"] = proxy
    m["_det"] = 3
    return m


def isin_meta(isin):
    """Fondo nuevo con el screener caido: security_details acepta el ISIN (idtype=isin) y devuelve su SecId; la meta se completa despues con meta_from_details."""
    try:
        d = get(f"{BASE}/security_details/{isin}", dict(viewId="MFsnapshot", idtype="isin", responseViewFormat="json", languageId="en-GB", currencyId="USD")).json()
    except Exception:   # noqa: BLE001
        return None
    d = d[0] if isinstance(d, list) and d else d
    if not isinstance(d, dict) or not d.get("Id"):
        return None
    return dict(SecId=d["Id"], ISIN=isin, LegalName=d.get("LegalName"), Distribution=None, FundId=None, _prev=True, _ms_date=None)


def dist_from_series(secid):
    """Tipo de distribucion (acc/inc) medido en los datos, sin screener: en un fondo acumulativo el retorno del precio y el retorno total de 1 año
    coinciden; en uno que reparte el total supera al precio. Verificado el 2026-11-17: clases acc dan dif 0,00; Man Dynamic Income Net-Dist da 6,4 a 6,9 puntos."""
    end = time.strftime("%Y-%m-%d")
    start = (pd.Timestamp.today() - pd.DateOffset(years=1)).strftime("%Y-%m-%d")
    p, t = series(secid, "price", start, end), series(secid, "cum", start, end)
    if p is None or t is None or len(p) < 100 or len(t) < 100:
        return None
    gap = (t.iloc[-1] / t.iloc[0] - p.iloc[-1] / p.iloc[0]) * 100
    return "inc" if gap > 0.3 else "acc"


def screener_row(isin):
    global SCREENER_DOWN
    if not SCREENER_DOWN:
        try:
            for universe in ("FOALL$$ALL", "ETALL$$ALL"):
                r = get(f"{BASE}/security/screener", dict(
                    page=1, pageSize=5, outputType="json", version=1, languageId="en-GB", currencyId="USD",
                    universeIds=universe, securityDataPoints="|".join(FIELDS), filters=f"ISIN:EQ:{isin}")).json()
                if r.get("rows"):
                    return r["rows"][0]
            return None
        except requests.HTTPError as e:
            if getattr(e.response, "status_code", None) != 401:
                raise
            SCREENER_DOWN = True
            print("AVISO: el screener de Morningstar devuelve 401. Modo degradado: NAV, cartera y benchmarks se bajan igual (security_details y "
                  "timeseries andan); comisiones, categoria, patrimonio y estrellas se toman de la corrida anterior.", flush=True)
    return prev_meta(isin) or isin_meta(isin)


def details(secid):
    d = get(f"{BASE}/security_details/{secid}", dict(
        viewId="MFsnapshot", idtype="msid", responseViewFormat="json", languageId="en-GB", currencyId="USD")).json()
    if isinstance(d, list):
        return d[0] if d else {}   # algunos fondos (p.ej. KYG789771162) devuelven una lista vacia: queda sin benchmark ni gestores
    return d


def series(secid, kind, start, end):
    """Serie diaria en dias habiles. kind='price' (NAV) o 'cum' (retorno acumulado % -> nivel base 100)."""
    endpoint = "timeseries_price" if kind == "price" else "timeseries_cumulativereturn"
    for universe in ("FOALL$$ALL", "ETALL$$ALL", "IXALL$$ALL"):
        try:
            data = get(f"https://lt.morningstar.com/api/rest.svc/{endpoint}/{KEY}", dict(
                id=f"{secid}]2]0]{universe}", currencyId="USD", idtype="Morningstar", frequency="daily",
                startDate=start, endDate=end, performanceType="", outputType="COMPACTJSON"), timeout=60).json()
        except Exception:   # noqa: BLE001
            continue
        if data:
            s = pd.Series([v for _, v in data], index=pd.to_datetime([t for t, _ in data], unit="ms").normalize(), dtype=float)
            s = s[~s.index.duplicated(keep="last")].sort_index()
            s = s[s.index.dayofweek < 5]
            return s if kind == "price" else 100 * (1 + s / 100)
    return None


def short_name(legal):
    n = re.sub(BOILER, " ", str(legal), flags=re.I).replace(" - ", " ")
    t = re.sub(r"\s+", " ", n).strip().split()
    while len(t) > 2 and t[-1].upper() in NOISE:
        t.pop()
    n = " ".join(t)
    return n if len(n) <= 60 else n[:59].rstrip() + "…"


# Subgrupos dentro de una pestaña: Equity Sector y Alternativos se abren por categoria Morningstar; las pestañas con columna Sesgo en la hoja, por sesgo.
SUB_POR_CATEGORIA = {"Equity Sector", "Alternativos Descorrelacionados"}
SUB_POR_SESGO = {"Global EM Bond", "Global EM Bond Local Currency", "Global EM Corporate Bond", "Other Bond"}
# Fondos que Morningstar hoy no clasifica en un sector pero la hoja si (columna Categoria de la hoja, leida el 2026-11-04).
CAT_HOJA = {"LU2967930277": "Sector Equity Alternative Energy", "LU2701599156": "Sector Equity Industrial Materials",
            "LU2145463704": "Sector Equity Industrial Materials", "LU3231124366": "Sector Equity Industrial Materials"}


def sub_of(tab, isin, cat):
    """(subgrupo, tipo) de un fondo: categoria de sector / de la estrategia, o sesgo. (None, None) si la pestaña no se abre."""
    if tab in SUB_POR_CATEGORIA:
        c = CAT_HOJA.get(isin) or cat or "Sin categoría"
        return c.replace("Sector Equity ", ""), "Categoría"
    if tab == "Equity Income":
        return SESGO_EI.get(isin, "Sin clasificar"), "Sesgo"
    if tab == "Large-Cap Blend":
        return SESGO_LCB.get(isin, "Sin clasificar"), "Sesgo"
    if tab == "Large-Cap Growth":
        return SESGO_LCG.get(isin, "Sin clasificar"), "Sesgo"
    if tab == "Large-Cap Value":
        return SESGO_LVG.get(isin, "Sin clasificar"), "Sesgo"
    if tab == "Emerging Markets Equity":
        return SESGO_EMEQ.get(isin, "Sin clasificar"), "Sesgo"
    if tab == "USD+Global Flexible Bond":
        return SESGO_FLEX.get(isin, "Sin clasificar"), "Sesgo"
    if tab in SUB_POR_SESGO:
        return SESGO.get(isin, "Sin clasificar"), "Sesgo"
    return None, None


def load_universe():
    uni = [(tab, isin) for tab, s in RAW.items() for isin in s.split()]
    extra = HERE / "altas_aprobadas.csv"   # columnas: grupo,isin (las agrega quien aprueba un pedido de alta)
    if extra.exists():
        with open(extra, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("isin") and r["isin"] not in {i for _, i in uni}:
                    uni.append((r["grupo"], r["isin"].strip().upper()))
    return uni


EQUITY_GROUPS = {"Large-Cap Value", "Equity Sector", "Equity Income", "Large-Cap Blend", "Large-Cap Growth", "Emerging Markets Equity"}   # P/E forward solo en renta variable; el resto de las pestañas muestra YTM y duracion


def ytm_clean(bs):
    """YTM en %. Morningstar a veces la entrega como fraccion (0,0491 = 4,91%): se detecta contra el current yield o el cupon promedio
    (misma regla del Fund Comparator); sin referencia, un valor menor a 0,5 se toma como fraccion."""
    ytm = bs.get("YieldToMaturity")
    if ytm is None:
        return None
    ref = bs.get("CurrentYield") or bs.get("AverageCoupon")
    if 0 < ytm < 1:
        if ref is None:
            return ytm * 100 if ytm < 0.5 else ytm
        if 0.4 * ref <= ytm * 100 <= 2.5 * ref:
            return ytm * 100
    return ytm


def stats_from(det, tab):
    """YTM, duracion modificada (renta fija) y P/E forward (renta variable) de la cartera del fondo.
    'ProspectiveEarningsYield' de Morningstar es en realidad un multiplo P/E (verificado 2026-11-04: S&P 500 18,3 < trailing 23,4; MSCI EM 8,6 < 12,2)."""
    p = (det.get("Portfolios") or [{}])[0]
    bs, es = p.get("BondStatistics") or {}, p.get("EquityStatistics") or {}
    pe = es.get("ProspectiveEarningsYield")
    return dict(date=(p.get("Date") or "")[:10] or None, ytm=ytm_clean(bs), mod=bs.get("ModifiedDuration"),
                pe=pe if (tab in EQUITY_GROUPS and pe) else None,
                dy=es.get("ProspectiveDividendYield") if tab in EQUITY_GROUPS else None)   # dividend yield esperado de la cartera, en %


def fund_stats(tab, m, det):
    """Estadisticas de cartera con respaldo: la cartera es del fondo, asi que si la clase no las trae se prueban hasta 5 clases hermanas."""
    st = stats_from(det, tab)
    st.update(src="clase", eff=m.get("EffectiveDuration"))
    keys = ("pe", "dy") if tab in EQUITY_GROUPS else ("ytm", "mod")
    if any(st[k] is None for k in keys):
        fid = None if SCREENER_DOWN else (m.get("FundId") or (screener_row(m["ISIN"]) or {}).get("FundId"))   # sin screener no hay clases hermanas: se usa lo previo (abajo)
        rows = get(f"{BASE}/security/screener", dict(
            page=1, pageSize=8, outputType="json", version=1, languageId="en-GB", currencyId="USD", universeIds="FOALL$$ALL",
            securityDataPoints="SecId|EffectiveDuration", filters=f"FundId:EQ:{fid}")).json().get("rows", []) if fid else []
        for h in [x for x in rows if x["SecId"] != m["SecId"]][:5]:
            if st["eff"] is None and h.get("EffectiveDuration") is not None:
                st["eff"] = h["EffectiveDuration"]
            if all(st[k] is not None for k in keys):
                break
            s2 = stats_from(details(h["SecId"]), tab)
            filled = [k for k in keys if st[k] is None and s2[k] is not None]
            for k in filled:
                st[k] = s2[k]
            if filled:
                st.update(src="clase hermana", date=s2["date"] or st["date"])
    if SCREENER_DOWN:   # lo que la cartera de la clase no trae y venia de una clase hermana: se conserva lo de la corrida anterior
        pf = prev_funds().get(m.get("ISIN")) or {}
        got = [k for k, pk in (("ytm", "ytm"), ("mod", "dmod"), ("eff", "deff"), ("pe", "pe"), ("dy", "dy")) if st.get(k) is None and pf.get(pk) is not None]
        for k, pk in (("ytm", "ytm"), ("mod", "dmod"), ("eff", "deff"), ("pe", "pe"), ("dy", "dy")):
            if k in got:
                st[k] = pf[pk]
        if got:
            st.update(src="corrida anterior", date=pf.get("st_date") or st.get("date"))
    # plausibilidad: un dato fuera de rango es un error de Morningstar, no un resultado
    if st["ytm"] is not None and not -2 < st["ytm"] < 40:
        st["ytm"] = None
    for k, lo, hi in (("mod", -1, 40), ("eff", -1, 40), ("pe", 2, 150), ("dy", 0, 15)):
        if st[k] is not None and not lo < st[k] < hi:
            st[k] = None
    return st


def fetch_inst(isin, parent, end, refresh):
    """Clase institucional de un fondo del universo (candidatas en inst_raw.py): ficha por ISIN y retorno total diario en USD.
    Siempre 'cum' (timeseries_cumulativereturn): es retorno total reinvertido, sirve igual para clases acumulativas y distributivas, y evita medir la distribucion
    de cada una. Cache por dia (los errores definitivos tambien; los de red no, para reintentar)."""
    CACHE.mkdir(exist_ok=True)
    cf = CACHE / f"inst_{isin}_{end}.pkl"
    if cf.exists() and not refresh:
        return dict(pickle.loads(cf.read_bytes()), parent=parent)   # el padre puede haber cambiado desde que se guardo el cache
    res = dict(isin=isin, parent=parent, error=None)
    try:
        d = get(f"{BASE}/security_details/{isin}", dict(viewId="MFsnapshot", idtype="isin", responseViewFormat="json", languageId="en-GB", currencyId="USD")).json()
        d = d[0] if isinstance(d, list) and d else d
        if not isinstance(d, dict) or not d.get("Id"):
            res["error"] = "Morningstar no tiene la clase"
        else:
            nav = series(d["Id"], "cum", CAL_START, end)
            if nav is None or len(nav) < 30:
                res["error"] = "sin serie de NAV"
            else:
                num = lambda x: float(x) if x not in (None, "") else None   # noqa: E731
                pur = (d.get("PurchaseDetails") or [{}])[0]
                res.update(nav=nav, meta=dict(
                    secid=d["Id"], legal=d.get("LegalName"), dom=d.get("Domicile"), inception=(d.get("InceptionDate") or "")[:10],
                    ongoing=num(d.get("OngoingCharge")), mgmt=num(d.get("ManagementFee")), perf=num(d.get("PerformanceFee")),
                    minimo=(pur.get("InitialInvestment") or {}).get("Value"), aum=num(((d.get("NetAssetValues") or [{}])[0]).get("DayEndValue"))))
    except Exception as e:   # noqa: BLE001
        return dict(isin=isin, parent=parent, error=f"{type(e).__name__}: {e}", transient=True)
    cf.write_bytes(pickle.dumps(res))
    return res


def fetch_fund(tab, isin, end, refresh):
    """Todo lo que se baja de un fondo; cacheado por dia para que una corrida cortada se pueda retomar."""
    CACHE.mkdir(exist_ok=True)
    cf = CACHE / f"{isin}_{end}.pkl"
    if cf.exists() and not refresh:
        res = pickle.loads(cf.read_bytes())
        if res.get("meta", {}).get("_prev") and res["meta"].get("_det") != 3:   # cache hecho con screener caido y sin refrescar la meta desde details
            try:   # se parte de los datos pristinos de la ultima corrida con screener (no de la meta ya modificada que quedo en el cache)
                base = prev_meta(isin) or res["meta"]
                res["meta"] = meta_from_details(base, details(res["meta"]["SecId"]))
                cf.write_bytes(pickle.dumps(res))
            except Exception:   # noqa: BLE001
                pass
        if res.get("error") or "stats" in res:
            return res
        try:   # cache de una version anterior: solo falta sumar las estadisticas de cartera
            res["stats"] = fund_stats(tab, res["meta"], details(res["meta"]["SecId"]))
            cf.write_bytes(pickle.dumps(res))
        except Exception:   # noqa: BLE001
            res["stats"] = None
        return res
    res = dict(tab=tab, isin=isin, error=None)
    try:
        m = screener_row(isin)
        if not m:
            res["error"] = "no esta en el screener de Morningstar"
            return res
        det = details(m["SecId"])
        if m.get("_prev"):
            m = meta_from_details(m, det)
            if not m.get("Distribution"):   # fondo nuevo sin screener: se mide en la serie; si no alcanza, acumulativo (asi era el universo entero el 12-nov)
                m["Distribution"] = dist_from_series(m["SecId"]) or "acc"
                m["_proxy"] = (m.get("_proxy") or []) + ["distribucion"]
        dist = str(m.get("Distribution") or "").lower()
        kind = "cum" if dist.startswith("inc") else "price"
        nav = series(m["SecId"], kind, CAL_START, end)
        if nav is None or len(nav) < 30:
            res["error"] = "serie de NAV vacia o con menos de 30 datos"
            return res
        fb = [b for b in (det.get("FundBenchmark") or []) if b.get("Id")]
        bm = max(fb, key=lambda x: x.get("Weighting") or 0) if fb else None
        catbm = (det.get("Benchmark") or [{}])[0]
        res.update(meta=m, nav=nav, nav_kind=kind, stats=fund_stats(tab, m, det),
                   bm=dict(id=bm["Id"], name=bm.get("Name"), multi=len(fb) > 1) if bm else None,
                   catbm=dict(id=catbm["Id"], name=catbm.get("Name")) if catbm.get("Id") else None,
                   strategy=(det.get("InvestmentStrategy") or "")[:700],
                   managers=[dict(n=f"{x.get('GivenName') or ''} {x.get('FamilyName') or ''}".strip(), since=(x.get("StartDate") or "")[:10])
                             for x in (det.get("ManagerList") or []) if x.get("FamilyName")][:5],
                   docs=[dict(t=x.get("DocumentTypes"), d=(x.get("EffectiveDate") or "")[:10], mk=x.get("Markets")) for x in (det.get("Documents") or [])])
    except Exception as e:   # noqa: BLE001
        res["error"] = f"{type(e).__name__}: {e}"
        return res
    cf.write_bytes(pickle.dumps(res))
    return res


# ---------- metricas ----------
def at(s, d):
    """Ultimo valor con fecha <= d (None si la serie todavia no existia)."""
    x = s.loc[:d]
    return (x.iloc[-1], x.index[-1]) if len(x) else (None, None)


def ret_between(s, d0, d1):
    v1, _ = at(s, d1)
    v0, i0 = at(s, d0)
    if v0 is None or v1 is None or i0 < s.index[0] or s.index[0] > d0 + pd.Timedelta(days=STALE_DAYS):
        return None
    return v1 / v0 - 1


def metrics(s, asof):
    """Retornos por periodo al corte comun. 3A y 5A anualizados. None = el fondo no tiene esa historia."""
    D = pd.DateOffset
    base = {
        "1S": asof - pd.Timedelta(days=7), "1M": asof - D(months=1), "3M": asof - D(months=3), "6M": asof - D(months=6),
        "YTD": pd.Timestamp(asof.year - 1, 12, 31), "MTD": asof.replace(day=1) - pd.Timedelta(days=1),
        "1A": asof - D(years=1), "3A": asof - D(years=3), "5A": asof - D(years=5),
    }
    m = {k: ret_between(s, d0, asof) for k, d0 in base.items()}
    for k, n in (("3A", 3), ("5A", 5)):
        if m[k] is not None:
            m[k] = (1 + m[k]) ** (1 / n) - 1
    cy = {}
    for y in range(asof.year - 5, asof.year):
        cy[str(y)] = ret_between(s, pd.Timestamp(y - 1, 12, 31), pd.Timestamp(y, 12, 31))
    cy[str(asof.year)] = m["YTD"]
    m["cy"] = cy
    r = s.pct_change(fill_method=None).dropna()
    for k, y in (("vol1A", 1), ("vol3A", 3)):
        w = r.loc[asof - D(years=y):]
        full = s.index[0] <= asof - D(years=y) + pd.Timedelta(days=STALE_DAYS)
        m[k] = float(w.std() * np.sqrt(252)) if full and len(w) > 100 else None
    w = s.loc[asof - D(years=3):]
    m["mdd3A"] = float((w / w.cummax() - 1).min()) if s.index[0] <= asof - D(years=3) + pd.Timedelta(days=STALE_DAYS) else None
    return m


def pack(s, cal):
    """Serie sobre el calendario comun, rebasada a 100 en su primer dia; (indice de inicio, valores) con 2 decimales."""
    x = s.reindex(cal).ffill(limit=STALE_DAYS)
    first = x.first_valid_index()
    if first is None:
        return None
    x = x.loc[first:]
    return dict(s=int(cal.get_loc(first)), v=[None if pd.isna(v) else round(float(v) / float(x.iloc[0]) * 100, 2) for v in x])


def clean(o):
    """NaN/inf -> None: JSON no los admite y el navegador no puede leer el archivo (pasaba en el mdd3A de clases con poca historia)."""
    if isinstance(o, float):
        return o if np.isfinite(o) else None
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean(v) for v in o]
    return o


def write_gz(path, obj):
    obj = clean(obj)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def slug(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--workers", type=int, default=5)
    a = ap.parse_args()

    end = pd.Timestamp.today().normalize().strftime("%Y-%m-%d")
    uni = load_universe()
    if a.limit:   # prueba: unos pocos fondos de cada pestana
        seen, sub = {}, []
        for tab, isin in uni:
            seen[tab] = seen.get(tab, 0) + 1
            if seen[tab] <= max(1, a.limit // len(RAW)):
                sub.append((tab, isin))
        uni = sub
    print(f"{len(uni)} fondos, hasta {end}")
    t0 = time.time()
    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(lambda x: fetch_fund(x[0], x[1], end, a.refresh), uni))
    print(f"descarga: {time.time() - t0:.0f}s")

    errors = [(r["isin"], r["error"]) for r in res if r["error"]]
    ok = [r for r in res if not r["error"]]
    if not ok:
        raise SystemExit("no se pudo bajar ningun fondo")

    # clases institucionales de los fondos que se bajaron bien
    t0 = time.time()
    jobs = [(i, r["isin"]) for r in ok for i in INST.get(r["isin"], "").split()]
    with ThreadPoolExecutor(a.workers) as ex:
        inst_res = list(ex.map(lambda x: fetch_inst(x[0], x[1], end, a.refresh), jobs))
    print(f"clases institucionales: {len(jobs)} pedidas, {sum(1 for r in inst_res if not r['error'])} con serie, {time.time() - t0:.0f}s")

    last_raw = {r["isin"]: r["nav"].index[-1] for r in ok}
    # Corte = la ultima fecha con NAV en al menos ASOF_MIN de los fondos (decision del usuario 2026-11-30: llegar al ultimo dia habil aunque algunos
    # fondos publiquen con 1-2 dias de rezago; a esos se les arrastra el ultimo NAV, hasta STALE_DAYS, y quedan contados en `n_lag`).
    lasts = pd.Series(list(last_raw.values())).dt.normalize()
    asof = max(d for d in lasts.unique() if (lasts >= d).mean() >= ASOF_MIN)
    asof = pd.Timestamp(asof).normalize()
    cal = pd.bdate_range(CAL_START, asof)
    print(f"fecha comun de corte (asof): {asof:%Y-%m-%d}")

    funds, bundles, bm_need = [], {}, {}
    for r in ok:
        m = r["meta"]
        s = r["nav"].loc[:asof]
        if len(s) < 30:
            errors.append((r["isin"], "menos de 30 datos al corte"))
            continue
        stale = (asof - last_raw[r["isin"]]).days > STALE_DAYS and last_raw[r["isin"]] < asof
        p = pack(s, cal)
        if p is None:
            errors.append((r["isin"], "sin datos en el calendario"))
            continue
        bundles.setdefault(r["tab"], {})[r["isin"]] = p
        bmid = r["bm"]["id"] if r["bm"] else None
        for b in (r["bm"], r["catbm"]):
            if b:
                bm_need.setdefault(b["id"], b.get("name"))
        funds.append(dict(
            isin=r["isin"], secid=m["SecId"], name=short_name(m.get("LegalName")), legal=m.get("LegalName"), grupo=r["tab"],
            cat=m.get("CategoryName"), cia=m.get("FundCompanyName"), dom=m.get("Domicile"), dist=m.get("Distribution"),
            aum=m.get("FundTNAV"), ongoing=m.get("OngoingCharge"), mgmt=m.get("ManagementFee"), perf=m.get("PerformanceFee"),
            minimo=m.get("InitialPurchase"), stars=m.get("StarRatingM255"), inception=(m.get("InceptionDate") or "")[:10],
            nav_kind=r["nav_kind"], first=s.index[0].strftime("%Y-%m-%d"), last=last_raw[r["isin"]].strftime("%Y-%m-%d"), stale=bool(stale),
            bm=r["bm"], catbm=r["catbm"], bm_id=bmid, strategy=r["strategy"], managers=r["managers"], yield_=m.get("Yield_M12"),
            duration=m.get("EffectiveDuration"), port_date=(m.get("PortfolioDate") or "")[:10], docs=r["docs"],
            # YTM y duracion solo en renta fija (en un fondo de acciones describen su caja, no la estrategia); P/E solo en renta variable
            ytm=None if r["tab"] in EQUITY_GROUPS else (r.get("stats") or {}).get("ytm"),
            dmod=None if r["tab"] in EQUITY_GROUPS else (r.get("stats") or {}).get("mod"),
            deff=None if r["tab"] in EQUITY_GROUPS else (r.get("stats") or {}).get("eff"),
            ms_date=(m.get("_ms_date") if m.get("_prev") else time.strftime("%Y-%m-%d")), meta_src=("screener" if not m.get("_prev") else "details" + ("+previo" if m.get("_ms_date") else "")), meta_proxy=m.get("_proxy") or None, cat_ms=m.get("CategoryNameMS"),
            pe=(r.get("stats") or {}).get("pe"), dy=(r.get("stats") or {}).get("dy"), st_date=(r.get("stats") or {}).get("date"), st_src=(r.get("stats") or {}).get("src"),
            sub=sub_of(r["tab"], r["isin"], m.get("CategoryName"))[0], sub_kind=sub_of(r["tab"], r["isin"], m.get("CategoryName"))[1],
            tilt=TILT_LCB.get(r["isin"]) if r["tab"] == "Large-Cap Blend" else TILT_LCG.get(r["isin"]) if r["tab"] == "Large-Cap Growth" else TILT_LVG.get(r["isin"]) if r["tab"] == "Large-Cap Value" else TILT_EMEQ.get(r["isin"]) if r["tab"] == "Emerging Markets Equity" else None,
            m=metrics(s, asof)))
    funds.sort(key=lambda f: (f["grupo"], -(f["aum"] or 0)))

    # clases institucionales: ficha + metricas en el indice (por fondo del universo) y NAV en archivos aparte ("<categoria>|inst"), que el navegador baja solo si se piden
    fby = {f["isin"]: f for f in funds}
    insts = {}
    for r in inst_res:
        if r["error"] or r["parent"] not in fby:
            if r["error"]:
                errors.append((r["isin"], f"clase institucional: {r['error']}"))
            continue
        par, m = fby[r["parent"]], r["meta"]
        s = r["nav"].loc[:asof]
        p = pack(s, cal) if len(s) >= 30 else None
        if p is None:
            errors.append((r["isin"], "clase institucional: menos de 30 datos al corte"))
            continue
        bundles.setdefault(par["grupo"] + "|inst", {})[r["isin"]] = p
        last = r["nav"].index[-1]
        insts.setdefault(par["isin"], []).append(dict(
            isin=r["isin"], secid=m["secid"], name=short_name(m["legal"]), legal=m["legal"], grupo=par["grupo"], parent=par["isin"], dom=m["dom"],
            inception=m["inception"], first=s.index[0].strftime("%Y-%m-%d"), last=last.strftime("%Y-%m-%d"),
            stale=bool((asof - last).days > STALE_DAYS and last < asof), ongoing=m["ongoing"], mgmt=m["mgmt"], perf=m["perf"],
            minimo=m["minimo"], aum=m["aum"], m=metrics(s, asof)))
    for v in insts.values():
        v.sort(key=lambda c: (c["first"], -(c["aum"] or 0)))   # la de mas historia primero

    # benchmarks (indice del prospecto y promedio de categoria de cada fondo) + indices de referencia
    bench = {}

    def get_bm(item):
        bid, name = item
        s = series(bid, "price", CAL_START, end)
        if s is None or len(s) < 30:
            s = series(bid, "cum", CAL_START, end)
        return bid, name, s
    items = list(bm_need.items()) + [(v, k) for k, v in REFERENCIAS.items() if v not in bm_need]
    with ThreadPoolExecutor(a.workers) as ex:
        for bid, name, s in ex.map(get_bm, items):
            if s is not None and len(s) >= 30:
                p = pack(s.loc[:asof], cal)
                if p:
                    bench[bid] = dict(name=name, **p)
            else:
                errors.append((bid, f"benchmark sin serie: {name}"))
    refs = {k: v for k, v in REFERENCIAS.items() if v in bench}

    # escritura: un archivo por pestana en tandas de 50 fondos (el navegador baja solo las que usa)
    chunks = {}
    for tab, d in bundles.items():
        isins = list(d)
        parts = [isins[i:i + 50] for i in range(0, len(isins), 50)]
        chunks[tab] = []
        for k, part in enumerate(parts):
            fn = f"nav/{slug(tab)}-{k + 1}.json.gz"
            write_gz(OUT / fn, {i: d[i] for i in part})
            chunks[tab].append(dict(file=fn, isins=part))
    write_gz(OUT / "bench.json.gz", bench)
    subs = {}
    for g in RAW:
        cnt = {}
        for f in funds:
            if f["grupo"] == g and f["sub"]:
                cnt[f["sub"]] = cnt.get(f["sub"], 0) + 1
        if cnt:
            kind = next(f["sub_kind"] for f in funds if f["grupo"] == g)
            subs[g] = dict(kind=kind, items=sorted(cnt, key=lambda k: (k == "Sin clasificar", k == "Sin categoría", -cnt[k], k)))
    index = dict(subs=subs, generated=time.strftime("%Y-%m-%d %H:%M"), asof=asof.strftime("%Y-%m-%d"), n_lag=sum(1 for f in funds if f["last"] < asof.strftime("%Y-%m-%d") and not f["stale"]), cal_start=CAL_START, n_days=len(cal),
                 grupos=list(RAW), chunks=chunks, refs=refs, funds=funds, inst=insts,
                 meta_note=("Screener de Morningstar caido (401): comisiones, categoria, estrellas, minimo y yield se refrescaron desde security_details; "
                            "patrimonio del fondo, tipo de distribucion y duracion efectiva son de la corrida anterior."
                            if SCREENER_DOWN else None),
                 errors=[dict(id=i, motivo=e) for i, e in errors])
    write_gz(OUT / "funds.json.gz", index)

    nst = sum(f["stale"] for f in funds)
    print(f"\n{sum(len(v) for v in insts.values())} clases institucionales en {len(insts)} fondos")
    print(f"{len(funds)} fondos escritos | {len(bench)} benchmarks | errores/avisos: {len(errors)} | NAV atrasado: {nst}")
    for k in ("1M", "YTD", "1A", "3A", "5A"):
        print(f"  con retorno {k}: {sum(f['m'][k] is not None for f in funds)}")
    print("  cobertura de estadisticas de cartera por categoria (fondos | YTM | dur. modificada | dur. efectiva | P/E | de clase hermana):")
    for g in RAW:
        fs = [f for f in funds if f["grupo"] == g]
        print(f"    {g:34s} {len(fs):4d} | {sum(f['ytm'] is not None for f in fs):4d} | {sum(f['dmod'] is not None for f in fs):4d} | "
              f"{sum(f['deff'] is not None for f in fs):4d} | {sum(f['pe'] is not None for f in fs):4d} | {sum(f['st_src'] == 'clase hermana' for f in fs):3d}")
    for i, e in errors[:25]:
        print("  [aviso]", i, e)
    size = sum(p.stat().st_size for p in OUT.rglob("*.gz"))
    print(f"tamano total: {size / 1e6:.1f} MB")
    if not a.limit and len(funds) < 0.85 * len(load_universe()):   # Morningstar caido o cambio de API: que no se publique una web a medias
        raise SystemExit(f"solo {len(funds)} de {len(load_universe())} fondos: no se publica")


if __name__ == "__main__":
    main()
