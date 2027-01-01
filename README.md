# 5TC v1.11 — Mesa de lectura BTC a 5 minutos

5TC muestra en una pantalla el mercado BTC Up/Down de cinco minutos de Polymarket. No envía órdenes, no pide wallet y no presenta el score como probabilidad. La decisión visible permanece en **ABSTENERSE** hasta que haya una muestra grande y una ventaja medida.

Cualquiera puede clonar este repositorio y usarlo en su propio ordenador. No hace falta Grok Bot, ni una cuenta, ni esta máquina. El repositorio incluye `model/pretrained.json`, entrenado con el historial reconstruido. No incluye la base ni las descargas crudas. El aprendizaje en vivo sigue desde esos pesos. El informe está en `docs/backlearning.md`. En el holdout, 5TC no supera al favorito del mercado de forma consistente.

## Qué usa como precio

El contrato se resuelve con el TWAP Chainlink BTC/USD de 60 segundos.

- **Price to beat:** `eventMetadata.priceToBeat` de Gamma. En la ventana comprobada, la página de Polymarket mostró el mismo número redondeado a dos decimales. Si Gamma todavía no lo publicó, se usa `openPrice` de `polymarket.com/api/crypto/crypto-price` con `twapEnabled=true` y `twapLookbackSeconds=60`, que en esa misma ventana coincidió después con Gamma.
- **Precio actual:** último punto de `polymarket.com/api/crypto/price-history` con TWAP Chainlink de 60 s. Es la serie pública que la página carga para Current Price. En una comprobación simultánea, la página mostró `$49,229.51` y ese mismo punto del historial era `49229.51269240982`. El price to beat de esa ventana fue `$49,213.66` en la página y en Gamma.
- **Comprobación visible:** la mesa enseña los dos números y dice si coinciden con esos valores de Polymarket, con el mismo redondeo de dos decimales.

El socket antiguo `wss://ws-live-data.polymarket.com`, tema `crypto_prices_chainlink` y símbolo `btc/usd`, responde que los precios pasaron a PolyBolt. La página abre `wss://ws-live-v2.polymarket.com/ws` y pide un reto; el tick en vivo de PolyBolt exige credenciales CLOB y, para Chainlink, una clave Chainlink. Esas claves no están en este paquete. Sin ellas, el precio en vivo de la mesa es el historial TWAP público, no Binance. Binance sigue solo en el gráfico y en los indicadores técnicos.

## Decisión bloqueada

Cada ventana tiene una sola decisión: UP, DOWN o ABSTENERSE. El modelo puede esperar hasta 3 minutos desde la apertura. Al principio espera 90 segundos; después puede mover ese momento según el P&L de las apuestas en papel ya resueltas, siempre entre 0 y 180 segundos. Antes de los 3:00 también espera price to beat, precio actual y asks utilizables. A los 3:00 se bloquea sí o sí. La hora, el price to beat, el precio en vivo, los asks y la confianza quedan guardados y no cambian. El P&L público usa solo esa decisión y ese ask. Aunque la página muestre ABSTENERSE, se guarda la apuesta en papel que el modelo habría tomado en ese momento. Los precios y esa apuesta se siguen anotando hasta los 180 s, también después del bloqueo.

## Post-mortem

Cuando la ventana se resuelve, el programa compara la decisión con el resultado, guarda las señales del momento y escribe por qué acertó o falló. En una pérdida penaliza el patrón que empujó al lado equivocado. En un acierto refuerza las señales que sí apuntaban al resultado, salvo que el acierto venga del mercado y el residuo apuntara al otro lado: eso se marca como suerte. El historial y las lecciones se ven en la mesa. No hace falta un modelo externo.

## Instalar y ejecutar en tu PC

Hace falta Python 3.10 o superior. La mesa local no necesita Node ni `pip`.

### Windows (Lenovo u otro PC)

1. Instala Python desde [python.org](https://www.python.org/downloads/). En el instalador marca **Add python.exe to PATH**.
2. Descomprime el ZIP o clona el repositorio.
3. Abre PowerShell en esa carpeta.
4. Copia el ejemplo de configuración y edítalo:

```powershell
copy .env.example .env
notepad .env
```

5. Genera las credenciales en tu PC. No reutilices una contraseña antigua: `ADMIN_PASSWORD` y `ADMIN_SESSION_SECRET` anteriores se consideran expuestos.

```powershell
py -3 setup_env.py
```

El script crea o rota `.env` con una contraseña aleatoria nueva y un `ADMIN_SESSION_SECRET` independiente, también aleatorio. Muestra la contraseña una sola vez en esa terminal. No pisa en silencio el resto de ajustes que ya estén en `.env`. Al rotar el secreto y `ADMIN_SESSION_VERSION`, las sesiones de administrador anteriores dejan de valer. Reinicia `server.py` después. Guarda la contraseña; el script no la vuelve a mostrar.
6. Arranca la mesa:

```powershell
py -3 server.py
```

7. Abre `http://127.0.0.1:8000`.

Al arrancar `py -3 server.py`, el colector y el modelo quedan en marcha dentro de ese mismo proceso. No hace falta otro comando, y el navegador puede estar cerrado. `py -3 collect.py` sigue disponible si quieres un proceso aparte; si los dos están abiertos, solo uno graba.

Si `py` no existe, usa `python` en lugar de `py -3`.

### Linux

```bash
python3 setup_env.py
python3 server.py
```

`python3 server.py` ya graba y resuelve cada ventana, y actualiza el modelo, aunque no haya un navegador abierto. `python3 collect.py` es opcional. Si los dos procesos están abiertos, un arriendo en la base evita que graben a la vez.

`server.py` y `collect.py` leen `.env` junto a los archivos. Una variable que ya exista en el entorno no se pisa. El paquete no incluye `.env`.

`.env` está en `.gitignore` y no debe entrar en git. `.env.example` sí se queda en el repositorio, con valores de ejemplo y sin credenciales reales. El ZIP personal puede incluir tu propio `.env` solo para tu ordenador; no lo compartas. El ZIP de publicación no lleva `.env` ni ninguna contraseña o secreto real.

`setup_env.py` se puede volver a ejecutar para rotar la contraseña y el secreto. Cada rotación sube `ADMIN_SESSION_VERSION` e invalida las cookies de administrador anteriores.

## Dónde quedan los datos

- Base: `data/5tc.sqlite3`
- CSV del colector: `data/5tc-paper.csv`
- Exportación desde la mesa: `http://127.0.0.1:8000/api/paper.csv`

La mesa publicada también graba y aprende mientras el proceso Next sigue vivo. En local, `data/5tc-paper.csv` se actualiza solo mientras corre `server.py` o `collect.py`.

Si el proceso no está en marcha, el colector intenta marcar después la ventana perdida como resuelta y sin decisión. Esa ventana no entra en el acierto en vivo ni en el aprendizaje, porque faltan el ask y el spot del momento del bloqueo.

## Backlearning

En tu PC:

```powershell
py -3 backfill.py
```

```bash
python3 backfill.py
```

La descarga se guarda en `data/backfill-cache/` y puede reanudarse. Esa carpeta no se sube a git. El resultado que sí se publica es `model/pretrained.json`. El informe de método, fuentes y holdout está en `docs/backlearning.md`.

## Segundo colector y restauración

Un segundo PC, por ejemplo el Lenovo, puede grabar en su propia base. Al juntar, cada `window_start` queda una sola vez. Si una copia trae una decisión en vivo y la otra solo una ventana perdida, se conserva la decisión en vivo.

```powershell
py -3 merge_windows.py C:\ruta\5tc-lenovo.sqlite3
```

```bash
python3 merge_windows.py /ruta/5tc-lenovo.sqlite3
```

Para restaurar, detén `server.py`, copia de seguridad de `data/5tc.sqlite3` y vuelve a arrancar. Si la copia viene de otro equipo, fusiónala con `merge_windows.py` en lugar de sustituir la base a ciegas. La prueba `tests/test_restore.py` comprueba que una restauración y una segunda fusión no duplican ventanas.

## Modelo y recomendación

En las primeras ventanas guardadas se compararon, siempre walk-forward, el precio del mercado, el score físico, mezclas y varias regresiones en línea. El mercado tuvo el mejor Brier. Por eso el pronóstico arranca en el precio del mercado y solo puede añadir un residuo pequeño, aprendido con ventanas anteriores. La predicción de una ventana se guarda antes de conocer su resultado.

La página recomienda UP o DOWN solo si se cumplen todas estas condiciones:

- unas 3000 ventanas aprendidas;
- al menos 40 apuestas en papel ya resueltas, aunque la decisión pública siguiera en ABSTENERSE;
- el intervalo del acierto en esas recomendaciones supera el coste medio tras comisión;
- el intervalo del P&L medio tras comisión queda por encima de cero;
- el Brier del modelo no es peor que el del mercado.

El margen exigido baja de 10 puntos a 4 puntos conforme la muestra crece hacia 3000. Con pocas ventanas, un 80% de acierto no abre la recomendación. El panel muestra el tamaño de muestra, el acierto en las ventanas recomendadas, la cobertura, el P&L tras comisión frente al mercado y los intervalos. Aunque el umbral se cumpla, la app no envía órdenes.

`GET /api/paper/stats` es de solo lectura. Pide la cabecera `X-Paper-Stats-Token` con el valor de `PAPER_STATS_TOKEN`. Sin ese valor responde 503; con un token distinto, 401.

## Publicación

La publicación en Grok Build no ejecuta `server.py`. Usa el backend Next (`npm install` y `npm run build`). Ese backend guarda papel, comentarios, visitas y el modelo en Postgres. Al arrancar, registra y resuelve el papel cada 3 segundos, sin navegador. La app publicada es privada: un cron externo no atraviesa el acceso de Grok Bot. `/api/cron/paper` exige `Authorization: Bearer` con `CRON_SECRET` y solo sirve si el alojamiento puede llamarlo. Si el proceso Next se duerme, la recogida se detiene hasta la siguiente petición.

Cuando el registro resuelto llega a 500, 1.000 o 2.000, el servidor hace POST solo si `MILESTONE_WEBHOOK_URL` es una URL https puesta por el dueño. El aviso lleva `Authorization: Bearer` y el secreto `MILESTONE_WEBHOOK_SECRET`. Si falta la URL o el secreto, no se envía nada.

## Qué muestra

- Precio actual TWAP Chainlink publicado por Polymarket, con comprobación visible frente a esa fuente. Binance queda en el gráfico y en los indicadores.
- Una decisión bloqueada por ventana, historial de post-mortems y lecciones agregadas.
- Libro Polymarket por WebSocket del CLOB, con REST si el socket cae.
- Barrera, distancia estimada, P(UP) experimental, coste taker `0.05 × p × (1 − p)` y decisión.
- Registro en papel y panel del modelo aprendido.
- Calendario macro de EE. UU. y noticias GDELT. Si una fuente falla, no se inventan datos.

## Pruebas

```bash
node tests/test_indicators.js
node tests/test_engine.js
node tests/test_learn.mjs
node tests/test_decide.mjs
node tests/test_milestones.mjs
python3 -m unittest discover -s tests -v
```

En Windows: `py -3 -m unittest discover -s tests -v`.

## Límites

- El tick PolyBolt en vivo pide credenciales CLOB y una clave Chainlink. Sin ellas, el precio actual es el último TWAP público de Polymarket, no el socket autenticado.
- Una ventaja en papel no es una orden.
- Con unas pocas decenas de ventanas el modelo no recomienda. El veredicto sólido pide unas 3000.
- Polymarket puede restringir operar según la región. La página es solo lectura.
- El correo de comentarios solo sale si hay SMTP real. Sin él, el comentario se guarda.
- Esta versión no incluye aplicación de escritorio ni de móvil. El colector, el aprendizaje y la mesa web quedan separados para poder añadirlas después.
