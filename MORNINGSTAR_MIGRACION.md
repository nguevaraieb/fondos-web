# Conexión a Morningstar: memoria para migrar a otro proyecto

Fuente: proyecto `fondos-web` (`etl/build.py`, `Mutual Funds/morningstar_isins.py`, `Mutual Funds/flex_features.py`). Estado verificado el 2026-11-17.
Se usan los endpoints REST **públicos** de la web de Morningstar (`lt.morningstar.com`), sin cuenta ni contrato. No son una API oficial: pueden cambiar o cerrarse sin aviso (ya pasó con el screener, ver sección 3).

## 1. Conexión

| Dato | Valor |
|---|---|
| Base | `https://lt.morningstar.com/api/rest.svc/<KEY>` |
| KEY | `klr5zyak8x` (clave pública que usa la propia web de Morningstar; se pasa en la URL, no hay token ni cabecera de auth) |
| Cabecera | `User-Agent: Mozilla/5.0` (basta con eso) |
| Librerías | `requests`, `pandas`, `numpy` |
| Identificador interno | **SecId** de Morningstar (ej. `F00001ABCD`), distinto del ISIN. Se obtiene del ISIN (sección 2.1) |

Reglas de uso que aprendimos:
- Ritmo: con más de ~5 hilos en paralelo Morningstar responde 403/429. Usamos `ThreadPoolExecutor(5)`.
- Reintentos: ante 403/429/500/502/503 esperar progresivo (4, 8, 12... s, hasta 6 intentos). **Ante 401 NO reintentar** (no es transitorio; reintentar costó 2,4 horas sin bajar nada).
- Caché por día y por fondo (`cache/<ISIN>_<fecha>.pkl`) para poder retomar una corrida cortada.
- No buscar otra clave ni imitar un navegador para saltear un 401: en este entorno el sistema de permisos lo bloqueó, y no es una vía legítima.

```python
KEY = "klr5zyak8x"
BASE = f"https://lt.morningstar.com/api/rest.svc/{KEY}"
HDR = {"User-Agent": "Mozilla/5.0"}

def get(url, params, tries=6, timeout=90):
    last = None
    for k in range(tries):
        try:
            r = requests.get(url, params=params, headers=HDR, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code == 401:
                raise
            time.sleep(4 * (k + 1) if code in (403, 429, 500, 502, 503) else 1.5 * (k + 1))
    raise last
```

## 2. Endpoints y qué devuelve cada uno

### 2.1 `security_details`: ficha completa (el principal; sigue funcionando)
```
GET {BASE}/security_details/{id}
    viewId=MFsnapshot  idtype=msid|isin  responseViewFormat=json  languageId=en-GB  currencyId=USD
```
- `idtype=msid` con el SecId, o **`idtype=isin` con el ISIN**: así se resuelve ISIN → SecId (campo `Id` de la respuesta).
- Puede devolver una **lista** (a veces vacía, ej. KYG789771162): tomar `d[0]` si es lista; si está vacía, el fondo queda sin benchmark ni gestores.
- Campos útiles de la respuesta:
  - Estáticos: `LegalName`, `Domicile`, `InceptionDate`, `OngoingCharge`, `ManagementFee`, `PerformanceFee`, `ProviderCompany.Name`, `InvestmentStrategy` (texto del objetivo), `ManagerList[]` (GivenName, FamilyName, StartDate).
  - Mínimo de inversión: `PurchaseDetails[0].InitialInvestment.Value`.
  - Estrellas: `RiskAndRating[]` con `TimePeriod == "M255"` → `RatingValue`.
  - SRRI: `CollectedSRRI.Rank`.
  - Yield 12M: `YieldHistory` si `Type == "52"` → `Value`.
  - Benchmarks: `FundBenchmark[]` (Id, Name, Weighting; el índice del prospecto, tomar el de mayor `Weighting`) y `Benchmark[]` (el elemento con `Type == "Category"` es el promedio de la categoría Morningstar: Id y Name; así se lee la **categoría**).
  - Documentos: `Documents[]` (`DocumentTypes`, `EffectiveDate`, `Markets`). Tipo `52` = factsheet, pero el visor de Morningstar exige login (ver 4).
  - Cartera: `Portfolios[0]` con:
    - `Date` (fecha de cartera).
    - `BondStatistics`: `YieldToMaturity` (¡a veces viene como fracción, 0,0491 = 4,91%!), `ModifiedDuration`, `EffectiveMaturity`, `AverageCreditQualityCode`, `CurrentYield`, `AverageCoupon`.
    - `EquityStatistics`: `ProspectiveEarningsYield` (en realidad es un múltiplo P/E forward), `ProspectiveDividendYield` (%).
    - `GlobalBondSectorBreakdownLevel1` (códigos: 10 gobierno, 20 muni, 30 corporativo, 40 titulizado, 50 caja, 60 derivados), `CreditQualityBreakdown` (2 AAA ... 5 BBB, 6 BB, 7 B, 8 CCC, 9 NR), `AssetAllocations` (1 acción, 3 bono, 5 convertible, 6 otro). Cada uno es una lista de bloques con `SalePosition` (usar `'N'` = neto) y `BreakdownValues[{Type, Value}]`.
    - `PortfolioHoldings[]` (posiciones, con `Weighting`, `LocalCurrencyCode`).
    - `TotalMarketValues[]` (patrimonio de la cartera; ver trampa en 3).
- Hay fondos que no traen cartera: ahí no se puede calcular nada de composición (se clasifica por nombre/benchmark o se saca del universo).

### 2.2 `timeseries_price` y `timeseries_cumulativereturn`: precios (siguen funcionando)
```
GET https://lt.morningstar.com/api/rest.svc/timeseries_price/{KEY}
    id={SecId}]2]0]{UNIVERSO}  currencyId=USD  idtype=Morningstar  frequency=daily
    startDate=YYYY-MM-DD  endDate=YYYY-MM-DD  performanceType=  outputType=COMPACTJSON
```
- Cambiar `timeseries_price` por `timeseries_cumulativereturn` para el retorno acumulado en % (incluye distribuciones).
- `UNIVERSO` a probar en orden: `FOALL$$ALL` (fondos), `ETALL$$ALL` (ETF), `IXALL$$ALL` (índices). Si uno viene vacío, probar el siguiente.
- Respuesta COMPACTJSON: lista de `[timestamp_ms, valor]`. Convertir con `pd.to_datetime(t, unit="ms").normalize()`, quitar duplicados (`keep="last"`), ordenar y dejar solo días hábiles (`dayofweek < 5`).
- Para la serie acumulada: `nivel = 100 * (1 + s/100)`.
- **Regla de qué serie usar**: fondo acumulativo (`acc`) → `timeseries_price` (el NAV ya incluye todo); fondo que distribuye (`inc`) → `timeseries_cumulativereturn`, porque el precio ignora los dividendos.
- Sirve también para benchmarks e índices por su Id. SecIds de referencia verificados (retorno total en USD): S&P 500 `FOUSA08937`, MSCI World `XIUSA000PM`, MSCI ACWI `XIUSA04EXL`, MSCI EM `XIUSA04F2T`, Bloomberg US Agg `XIUSA000MC`, Bloomberg Global Agg `XIUSA000CU`, JPM EMBI Global Div. `FOUSA06D0U`.

### 2.3 `security/screener`: lo que hoy NO anda (401)
```
GET {BASE}/security/screener
    page=1 pageSize=5 outputType=json version=1 languageId=en-GB currencyId=USD
    universeIds=FOALL$$ALL   (o ETALL$$ALL)
    securityDataPoints=SecId|FundName|LegalName|ISIN|CategoryName|CategoryId|Currency|Distribution|FundTNAV|InceptionDate|Domicile|FundCompanyName|OngoingCharge|ManagementFee|PerformanceFee|MaxFrontEndLoad|InitialPurchase|StarRatingM255|SRRI|PrimaryBenchmarkId|EffectiveDuration|Yield_M12|PortfolioDate|FundId
    filters=ISIN:EQ:{isin}        (también FundId:EQ:{fundId}, para las clases hermanas)
```
- Devolvía `{"rows": [...]}` con una fila por clase, con campos que **ningún otro endpoint abierto da**: `FundTNAV` (patrimonio TOTAL del fondo), `Distribution` (acc/inc), `EffectiveDuration` (duración efectiva) y `CategoryName` fresca; también `FundId` para listar las clases hermanas de un fondo.
- También servía para descubrir universo por categoría (filtro por `CategoryId`); así se armó el universo en octubre.
- **Desde el 2026-11-16 devuelve 401 desde CloudFront** (bloqueo solo de este endpoint; la clave y los demás endpoints siguen andando). Si vuelve, `python etl/build.py --refresh`.

## 3. Los 4 datos que pidió el usuario y cómo se obtienen hoy (modo degradado, screener caído)

| Dato | Con screener | Sin screener (hoy) |
|---|---|---|
| Patrimonio total del fondo | `FundTNAV` | **No existe en endpoints abiertos** (se buscó el valor exacto en todo el JSON de `security_details`: no está). `details` solo da el patrimonio de la clase. Se arrastra de la última corrida con screener (`ms_date`); pasados 45 días se sustituye por `Portfolios[0].TotalMarketValues` (`SalePosition=="N"`) **solo si `CurrencyId=="USD"`** |
| Tipo de distribución | `Distribution` | **Se mide en la serie**: retorno total 1 año (`timeseries_cumulativereturn`) menos retorno de precio 1 año (`timeseries_price`); brecha > 0,3 puntos → `inc`, si no `acc` (clases acc dan 0,00; clases con reparto, 6-7 puntos) |
| Duración efectiva | `EffectiveDuration` | **No existe**; sustituto: `BondStatistics.ModifiedDuration` (mediana de diferencia 0,10 años, 86% dentro de ±0,5) |
| Categoría | `CategoryName` | `Benchmark[]` con `Type=="Category"` en `security_details` (cuidado: Morningstar renombró 62 categorías, ej. Sector Equity → Thematic Equity; si ya tenés una categoría propia, conservarla y guardar la nueva aparte) |

Trampas verificadas:
- **`TotalMarketValues` viene en la moneda base del fondo** (NOK, EUR, GBP en ~25% de los fondos). Usarlo sin mirar `CurrencyId` dio 17.746 millones para un fondo de ~1.900 millones de USD. Con solo USD: n=60, mediana 1,00 contra `FundTNAV`, 83% dentro de ±10%.
- No marcar nunca un dato sustituto como si viniera del screener. Se guarda `ms_date` (fecha del último dato real de screener), `meta_src` (`screener`/`details`/`details+previo`) y `meta_proxy` (qué campos son sustitutos). Un bug de este tipo (fecha de screener falsa) arrastró un patrimonio equivocado.
- Un dato que Morningstar no tiene vuelve como `None`: no inventarlo.
- `YieldToMaturity` como fracción: detectarlo comparando contra `CurrentYield`/`AverageCoupon` (si `0.4*ref <= ytm*100 <= 2.5*ref`, multiplicar por 100; sin referencia, `< 0.5` se toma como fracción). Rangos de plausibilidad: ytm (-2, 40), duraciones (-1, 40), P/E (2, 150), dividend yield (0, 15).
- La cartera es del fondo, no de la clase: si la clase no trae estadísticas, probar hasta 5 clases hermanas (requiere el screener por `FundId`).
- Series: un fondo puede tener huecos de NAV de años (PrivilEdge Payden EM debt: 2 años sin datos, daba 1A = 16%). Controlar el máximo hueco entre fechas, no solo los últimos 60 días.
- Windows: `python -I` ignora `PYTHONIOENCODING`; usar `python -X utf8`.

## 4. Documentos (factsheet, KID, prospecto)
Morningstar lista el documento en `Documents[]` pero su visor pide login: no hay link público. Alternativas probadas (2026-11-04 y 2026-11-16):
- Finect: `finect.com/doclegal?...&documenttype=<tipo>` (tipo 299 = KID, 1 = prospecto, 52 = factsheet). Sirve por SecId/ISIN, a veces con versión vieja (hay que fechar el PDF y quedarse con el más nuevo).
- Finanzfluss: `assets.finanzfluss.de/informer/documents/<ISIN>-factsheet.pdf` (en alemán, ~11 de 12 fondos).

## 5. Métricas de retorno (cómo se calculan sobre las series)
- Fecha común de corte `asof` = percentil 10 de las últimas fechas de NAV de todos los fondos; así todos se comparan al mismo día. Fondo "atrasado" si su último NAV queda a más de 5 días del corte.
- Retornos: 1S, 1M, 3M, 6M, YTD, MTD, 1A, 3A y 5A (3A y 5A anualizados), calendario de los últimos 5 años, volatilidad 1A y 3A (`std` de retornos diarios × √252), máximo drawdown 3A. Un período es `None` si el fondo no tiene esa historia (la primera fecha de la serie debe cubrir el inicio de la ventana, con tolerancia de 5 días).
- Calendario común de días hábiles (`pd.bdate_range`) y `ffill(limit=5)`; las series se rebasan a 100 en su primer día. En gráficos mostrar retorno acumulado en %, no base 100 (regla del usuario).

## 6. Esquema del registro por fondo que produce el ETL
`isin, secid, name, legal, grupo, cat, cia, dom, dist, aum, ongoing, mgmt, perf, minimo, srri, stars, inception, nav_kind, first, last, stale, bm, catbm, bm_id, strategy, managers, yield_, duration, port_date, docs, ytm, dmod, deff, pe, dy, st_date, st_src, ms_date, meta_src, meta_proxy, cat_ms, sub, sub_kind, m{retornos y riesgo}`.

## 7. Receta mínima para empezar en el otro proyecto
1. Copiar `get()`, `details()`, `series()`, `isin_meta()` y `dist_from_series()` de `etl/build.py` (unas 80 líneas).
2. Para cada ISIN: `isin_meta` (SecId) → `details(SecId)` → `series(SecId, "price"|"cum", inicio, fin)` según `dist_from_series`.
3. Probar primero con un solo fondo y verificar contra la ficha de Morningstar en el navegador: comisiones, estrellas, fecha de cartera y retorno 1 año.
4. Si necesitás patrimonio total y duración efectiva de forma confiable, las opciones son: reintentar el screener (puede haber vuelto), Bloomberg por ISIN, o un proveedor pago (EODHD, FE fundinfo, Morningstar Direct, FactSet, LSEG). Nada de eso está implementado.

## 8. Reglas de trabajo del usuario que conviene llevar
- Escribir siempre la ñ.
- Una pregunta no es una orden: responder y preguntar si avanzar.
- Verificar el aporte de cada fuente, no solo que cargue: una serie que descarga bien puede no aportar nada.
- No dar por descartada una fuente sin haberla probado de verdad (scraping incluido).
- Informes fieles: si un dato es un sustituto o falta, decirlo, no entregar proxies como si fueran el dato.
