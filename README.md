# Fondos IEB: portal de fondos para asesores

Web interna para ver, filtrar y comparar los fondos de la hoja **"Fondos por categoría"** (Google Sheets, id `1odPXQ20p3PIZXfCj3FBMcrk2HufbZ3hklCjEo8rQoP4`).
Datos de Morningstar (misma API pública que el Fund Comparator), en USD, una clase por fondo.

## Qué tiene la fase 1

- **Panorama**: mapa de rendimientos por categoría (mediana de MTD, 1M, 3M, 6M, YTD, 1A, 3A, 5A). Clic en una categoría abre todos sus fondos; clic en un fondo (casillero) lo manda al gráfico.
- **Explorador**: filtros (categoría de la hoja o de Morningstar, gestora, gasto, AuM, SRRI, estrellas, historia, comisión de éxito, texto), tabla ordenable, descarga a CSV.
- **Período global**: 1M, 3M, 6M, YTD, 1A, 3A, 5A, Máx, fechas a elección o un episodio de mercado. Recalcula las tablas y el gráfico.
- **Gráfico en %**: retorno acumulado, caída desde el máximo o retorno móvil de 12 meses, hasta 10 fondos + benchmark, con zoom y episodios sombreados.
- **Comparación** debajo del gráfico (retorno, anualizado, volatilidad, máx. caída, exceso vs benchmark, YTD/1A/3A/5A, gasto, AuM, YTM, duración y P/E) y dos botones: **Descargar PDF comparativo** (el informe completo del notebook Fund Comparator: 18+ páginas con características, costos, retorno total, años calendario, drawdowns y recuperación, riesgo-retorno, capture ratios, correlaciones, métricas extendidas, composición, renta fija, renta variable y ficha por fondo) e **Imprimir vista** (solo el gráfico y la tabla de la pantalla).
- **YTM, duración modificada y P/E forward** de la cartera de cada fondo, donde Morningstar los publica (YTM ~60% de la renta fija, duración modificada ~50%, P/E 208 de 210 fondos de renta variable). Sin duración modificada se muestra la efectiva con asterisco. Filtros por YTM mínima, duración máxima y P/E máximo.
- **Subgrupos** en el mapa de Panorama (flecha ▸ para abrir): Equity Sector por sus 15 categorías de sector, Alternativos Descorrelacionados por categoría (3) y las pestañas con Sesgo (Global EM Bond, EM Local Currency, EM Corporate, Other Bond) por cada sesgo. Clic en un subgrupo abre sus fondos; el Explorador tiene su filtro de subgrupo. El sesgo sale de `etl/sesgo_raw.py` (generado por `etl/make_sesgo.py` desde los CSV de `Mutual Funds/` y validado contra la hoja; si cambia el sesgo en la hoja, volver a correrlo).
- **Clases institucionales** (2026-11-27): cada fondo con clase institucional tiene en la tabla la columna "Clases inst." (flecha ▸ para desplegarlas) y "Inicio serie" (primer NAV de la clase elegida, para ver quién tiene poca historia). Cada clase muestra mínimo, gasto, inicio y retornos, y se puede marcar para el gráfico y el PDF. La lista sale de `etl/inst_raw.py` (generado por `python tools/make_inst.py` desde los `*_clases.csv` de `Mutual Funds/`): es institucional la clase USD con mínimo >= USD 100.000, o marcada institucional/mínimo en esos CSV, o con código de clase institucional (I, I2, IC, CI, Z, S...). Es una heurística: el mínimo y el gasto de cada clase están a la vista para que el asesor la juzgue. El NAV de estas clases se baja aparte (`<categoría>|inst`) solo si se despliegan.
- **Filtro por retorno** en el Explorador: "≥" o "≤" X% en un período (MTD, 1M, 3M, 6M, YTD, 1A, 3A y 5A anualizados, el período del gráfico o fechas a elección). Los fondos sin historia en el período quedan afuera.
- El filtro **Tilt** solo se habilita al elegir una categoría que tenga tilt (hoy Large-Cap Blend).
- Benchmark **T-Bill 3M (retorno total)**: índice ICE BofA US 3M Treasury Bill, en la lista de benchmarks del gráfico.
- Listados **paginados** (20 por página; 10, 20, 50, 100 o todos).
- **Episodios de mercado**: 15 predefinidos en `public/episodios.json` (editable) más los que cargue cualquier usuario. Tabla de retorno, máxima caída y exceso vs el benchmark del fondo dentro del episodio.
- **Pedir alta de un fondo** (valida el ISIN contra Morningstar) y pestaña de administración de pedidos.
- El estado (fondos, período, benchmark) queda en la URL: se puede compartir una comparación pegando el link.

Fase 2 (no hecha): comparador interactivo en pantalla con composición por industria y allocation contra benchmark (el PDF completo ya está).
**Después de la web:** ficha de fondo con factsheets (ver `CLAUDE.md`).

## Cómo funciona

```
Morningstar --(etl/build.py, todas las noches)--> private/data/*.json.gz --(api/, solo con login)--> navegador (public/)
```

- `etl/universe_raw.py`: los ISIN de cada pestaña de la hoja (la hoja manda; para agregar un fondo, pegar su ISIN o usar `etl/altas_aprobadas.csv` con `grupo,isin`).
- `etl/build.py`: baja ficha, NAV diario y benchmark de cada fondo, calcula métricas y escribe `private/data/`. Las métricas coinciden con las de la hoja (verificado contra Robeco BP US Premium al 20-10-2026).
- `api/`: login con Google (solo `@grupoieb.com.ar`), entrega de datos y base de pedidos/episodios.
- `public/`: la web (HTML + JS simple + ECharts por CDN). No hace falta Node para nada.

## Versión para compartir (un solo archivo)

```
python tools/export_html.py        # -> dist/fondos_ieb_AAAA-MM-DD.html (~10 MB)
```
Un único `.html` con la web y los datos adentro: se abre con doble clic en Chrome o Edge, sin servidor, login ni internet. Es una foto de los datos de la última corrida de `etl/build.py`. No tiene pedidos de alta ni el PDF comparativo (necesitan el servidor); los episodios nuevos quedan solo en el navegador de quien los crea. Contiene datos de Morningstar: compartir solo puertas adentro.

## El PDF comparativo

`report/fund_report.py` ejecuta el mismo código del notebook `Fund Comparator_MS Style/Fund Comparator.ipynb` (copiado en `report/fc_cells.json`). **Si cambiás el notebook, corré `python report/sync_from_notebook.py`.** Tarda 20-60 s y vuelve a bajar de Morningstar el NAV, la cartera y el benchmark de los fondos elegidos. Pendiente de validar en Vercel: tamaño de la función con pandas y matplotlib, y el tiempo máximo (`vercel.json`: 120 s).

## Publicarla en Render (camino recomendado, 2026-12-14)

Render corre `server.py`: sirve la web, el login con Google, los pedidos de alta, las selecciones guardadas y el PDF, y **actualiza los precios solo** (días hábiles, 04:00 de Argentina) o con el botón **Actualizar precios** (solo administradores; tarda 10 a 30 min y la web sigue andando con los datos viejos hasta que termina). Los datos viven en un disco persistente, no en git.

1. **GitHub** (una vez): cuenta en github.com, repositorio **privado** `fondos-web` (sin README). Desde esta carpeta: `git init`, `git add .`, `git commit -m "Portal de fondos"`, `git branch -M main`, `git remote add origin https://github.com/<usuario>/fondos-web.git`, `git push -u origin main`.
2. **Supabase (quién puede entrar)**: cuenta en supabase.com → *New project* (nombre `fondos-ieb`, región cercana, guardar la contraseña de la base). Cuando esté listo: *Project Settings → API* → copiar **Project URL** y la clave **anon / publishable** (nunca la `service_role`). Las personas habilitadas se crean en *Authentication → Users → Add user → Create new user* (mail, contraseña, tildar *Auto Confirm User*). Para sacar a alguien: borrarlo o *Ban user* (pierde el acceso como mucho a los 7 días, lo que dura su sesión). Sin envío de mails no hay "olvidé mi contraseña": el administrador le pone una nueva desde el mismo panel. En *Authentication → Sign In / Providers → Email* conviene apagar *Allow new users to sign up* para que nadie se registre solo.
3. **Render**: cuenta en render.com con "Continue with GitHub" → *New* → *Blueprint* → elegir el repo `fondos-web` (lee `render.yaml`). Pide `SUPABASE_URL`, `SUPABASE_ANON_KEY` y `ADMINS` (tu mail, el mismo que creaste en Supabase). Plan *Standard* con disco de 5 GB (verificar el precio vigente).
4. No hace falta configurar nada más: el login es un formulario propio (`public/login.html`) que valida contra Supabase.
5. **Primer arranque**: al no haber datos, el servidor baja todo solo (10 a 30 min; ver *Logs*). Después entrar con el mail de la empresa.

Cada `git push` a `main` redespliega la web sin perder datos ni pedidos (están en el disco). Para sumar una categoría o un fondo: correr los generadores en la PC (`etl/sesgo_*.py`, `etl/universe_raw.py`), `git push`, y apretar *Actualizar precios*.

## Probarla en tu PC

```
python etl/build.py --limit 17     # prueba rápida con ~1 fondo por categoría (o sin --limit: todo, 10-15 min)
python dev_server.py               # abrir http://localhost:8000  (sin login)
```

## (Alternativa anterior) Publicarla en Vercel

1. **GitHub**: crear cuenta en github.com, botón verde *New* → repositorio **privado** llamado `fondos-web` (sin README). Subir esta carpeta con git:
   ```
   cd fondos-web
   git init
   git add .
   git commit -m "Portal de fondos"
   git branch -M main
   git remote add origin https://github.com/<usuario>/fondos-web.git
   git push -u origin main
   ```
   Git pide iniciar sesión en el navegador la primera vez.
2. **Vercel**: cuenta en vercel.com con "Continue with GitHub". En *Settings → Tokens* crear un token. **No importar el repo desde Vercel**: lo publica el flujo de GitHub (los datos no viven en git).
3. **Secretos en GitHub** (repo → Settings → Secrets and variables → Actions → New secret): `VERCEL_TOKEN`. Luego, en Actions → "Actualizar datos y publicar" → *Run workflow*. La primera corrida crea el proyecto en Vercel.
4. **Google (login)**: en Google Cloud Console (cuenta del Workspace de grupoieb.com.ar) → APIs y servicios → Credenciales → ID de cliente OAuth (tipo "Aplicación web"). URI de redirección: `https://<tu-proyecto>.vercel.app/api/auth/callback`. Pantalla de consentimiento: tipo **Interno**.
5. **Variables en Vercel** (Project → Settings → Environment Variables): `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `SESSION_SECRET` (texto largo al azar), `APP_URL` (`https://<tu-proyecto>.vercel.app`), `ADMINS` (mails separados por coma). Después correr de nuevo el flujo.
6. **Base de pedidos y episodios**: en Vercel → Storage → *Upstash Redis* (plan gratuito). Agrega solas `UPSTASH_REDIS_REST_URL` y `UPSTASH_REDIS_REST_TOKEN`.

Pendiente de verificar en el primer despliegue real: que el flujo con `vercel deploy` suba `private/` (está en `.gitignore` pero no en `.vercelignore`) y que Vercel pase la ruta original a `api/index.py` (`vercel.json`).

## Limitaciones conocidas

- La key de Morningstar es la pública de su web (decisión del usuario, 2026-11-04); no hay licencia de redistribución.
- Los pedidos y episodios se guardan como una lista JSON (sin transacciones): sirve para pocas decenas de usuarios.
- Los gráficos usan retorno total en USD de la clase indicada; clases distributivas usan el retorno acumulado de Morningstar.
