# 5TC v1.07 — Mesa de lectura BTC a 5 minutos

5TC muestra en una pantalla el mercado BTC Up/Down de cinco minutos de Polymarket. No envía órdenes, no pide wallet y no presenta el score como probabilidad. La decisión visible permanece en **ABSTENERSE**.

## Qué usa como precio

El contrato se resuelve con el TWAP Chainlink BTC/USD de 60 segundos.

- **Barrera oficial:** `eventMetadata.priceToBeat` de Gamma. Si la ventana actual todavía no lo trae, se usa el `finalPrice` de la ventana anterior, que en las ventanas comprobadas coincide. Gamma cachea hasta 5 minutos; el servidor pide la URL con un parámetro variable.
- **Precio actual:** estimación con Binance. No es el TWAP Chainlink en vivo.
- **Respaldo de barrera:** TWAP de 60 s estimado con velas Binance de 1 s, solo si Gamma todavía no publicó el price to beat. La pantalla lo marca como estimado.

El socket antiguo `wss://ws-live-data.polymarket.com` ya no entrega precios. PolyBolt (`price.crypto` / `price.crypto.twap`) exige credenciales CLOB y una clave Chainlink. Esas claves no están en este paquete. El endpoint no documentado `polymarket.com/api/crypto/crypto-price` devolvió otra serie, distinta del `priceToBeat` de Gamma, y no se usa como barrera.

## Cómo ejecutarlo en local

Python 3.10+ y biblioteca estándar. No hace falta `pip`.

1. Copia `.env.example` a `.env`.
2. En `.env`, pon `ADMIN_PASSWORD` con una contraseña propia y `ADMIN_SESSION_SECRET` con un secreto aleatorio de 32 o más caracteres.
3. Arranca el servidor:

```bash
cp .env.example .env
python3 server.py
```

4. Abre `http://127.0.0.1:8000`.

`server.py` lee `.env` junto al propio archivo al arrancar. Una variable que ya exista en el entorno no se pisa. El paquete no incluye `.env`.

El registro en papel queda en `data/5tc.sqlite3`. El proceso local lo graba y lo resuelve solo, cada pocos segundos. Exportación: `http://127.0.0.1:8000/api/paper.csv`.

`GET /api/paper/stats` es de solo lectura. Pide la cabecera `X-Paper-Stats-Token` con el valor de `PAPER_STATS_TOKEN`. Sin ese valor responde 503; con un token distinto, 401.

La publicación en Grok Build no ejecuta `server.py`. Usa el backend Next de este mismo repositorio (`npm install` y `npm run build`). Ese backend sirve las mismas rutas `/api` y guarda papel, comentarios y visitas en Postgres. Al arrancar, el proceso registra y resuelve el papel cada minuto, sin navegador. `/api/cron/paper` hace el mismo trabajo si el alojamiento dispara esa ruta, y exige `Authorization: Bearer` con `CRON_SECRET`. El panel publicado se abre con la sesión de Grok Bot. En local, ese visor es simulado y no es una sesión real.

En la app publicada, `PAPER_STATS_TOKEN` se genera como secreto. La cabecera es `X-Paper-Stats-Token`. La app sigue privada.

Cuando el registro resuelto llega a 500, 1.000 o 2.000, el servidor hace POST solo si `MILESTONE_WEBHOOK_URL` es una URL https puesta por el dueño. El aviso lleva `Authorization: Bearer` y el secreto `MILESTONE_WEBHOOK_SECRET`. Si falta la URL o el secreto, no se envía nada. Cada hito se envía una sola vez. Si el envío falla, se reintenta con espera creciente.

## Qué muestra

- Spot Binance por WebSocket, con REST FALLBACK si el stream no abre. Hosts: `stream.binance.com` y `data-stream.binance.vision`.
- Libro Polymarket por `wss://ws-subscriptions-clob.polymarket.com/ws/market`, con REST si el socket cae, y nueva suscripción cada 5 minutos.
- Barrera, distancia estimada, P(UP) experimental, coste taker `0.05 × p × (1 − p)` y decisión ABSTENERSE.
- Registro en papel: acierto, Brier, tramos de calibración, P&L al ask tras comisión, y avance hacia 2,000 ventanas.
- Calendario macro de EE. UU. (XOOMAR, sin clave). Si no responde, no se inventan eventos.
- Noticias GDELT. Si hay 429 o corte, se muestra el último resultado válido o un vacío. No se inventan titulares.

## Pruebas

```bash
node tests/test_indicators.js
node tests/test_engine.js
python3 -m unittest discover -s tests -v
```

## Límites

- No hay TWAP Chainlink en vivo sin las claves de PolyBolt.
- El modelo no está calibrado. Hacen falta al menos 2,000 ventanas resueltas y ventaja tras comisión antes de hablar de una ventaja real.
- Esta VM puede estar en una región donde Polymarket restringe operar. La página es solo lectura.
- El correo de comentarios solo sale si hay SMTP real. Sin él, el comentario se guarda.
