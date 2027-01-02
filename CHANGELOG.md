# 5TC — CHANGELOG

## v2.7.1 — 2027-01-02

- La pantalla principal oculta textos de fuente, el título y el slug del mercado, varias métricas del libro, el papel, parte del modelo aprendido, el historial y cuatro iconos del lateral. Esos datos, el CSV y la lógica siguen en el código.
- El número junto a ENVIAR COMENTARIO era el recuento de ventanas guardadas en este aparato. Ahora muestra el total del modelo: 8,589 de base más cada ventana cerrada guardada después, y sube al cerrarse cada ventana.

## v2.7 — 2027-01-02

- Cerrar y volver a abrir la app ya no borra las ventanas, el historial, el papel ni las estadísticas. Quedan en el aparato y se cargan al arrancar.
- Interruptor BG discreto en la cabecera. Encendido, Android sigue en un servicio con aviso fijo y Windows se queda en la bandeja. En la web el aviso dice que solo funciona mientras la pestaña esté abierta. Apagado, no queda nada en segundo plano.
- Cada 5 ventanas cerradas se guarda el lote, se revisan aciertos y fallos y se prueba un ajuste. El modelo nuevo solo sustituye al actual si el acierto y el P&L tras $0.01 quedan iguales o mejores en el holdout reciente y en el histórico. Si no, se conserva el modelo y se anota el intento. Las versiones quedan guardadas para poder volver atrás.
- El post-mortem y el ciclo miran aparte las ventanas de baja convicción: confianza por debajo de 0,60 o precio a menos de 0,02% del price to beat. Esos fallos pesan un paso más en el ajuste, y una calibración que acerca la probabilidad aprendida al mercado solo entra si el mismo holdout no empeora. Desde el minuto 3 se sigue mostrando UP o DOWN con su confianza.

## v2.6.1 — 2027-01-02

- La decisión del minuto 3 se bloquea y se muestra con el reloj de la ventana, a los 180 s, sin esperar al siguiente sondeo.
- El bloqueo anticipado lee el precio de mercado aunque el ask del favorito pase de 95¢. Antes ese precio desaparecía y la regla no podía disparar. Los umbrales del holdout no cambian: en las ventanas en vivo revisadas, con ese precio, la del 2 de enero 06:10 UTC habría bloqueado UP a los 159 s.

## v2.6 — 2027-01-02

- Si el lado es muy claro antes de 3:00, la decisión se bloquea en ese segundo, con su confianza, y la caja marca anticipada. Si no, se bloquea a los 3:00 como antes y ya no cambia.
- El historial, el post-mortem y el papel guardan si el bloqueo fue anticipado y en qué segundo. El acierto anticipado y el del minuto 3 se cuentan por separado.
- En el holdout TWAP, 235 de 1289 ventanas se bloquearon antes de 3:00. Acertaron 233, 99,1% (Wilson 95%: 96,9%–99,8%). El segundo medio fue 155. El P&L medio tras $0.01, con el último trade como precio porque el ask histórico no está guardado, fue −0,006. Las 1054 que esperaron al minuto 3 acertaron 76,1% y su P&L medio fue −0,011.

## v2.5.3 — 2027-01-02

- La palabra grande y la insignia de Lectura Binance siguen la decisión pública: WAIT antes del minuto 3, el UP o DOWN bloqueado con su confianza, y WAIT al cerrar. El score y los factores quedan debajo como contexto técnico.
- El porcentaje junto al precio en vivo es el movimiento de esta ventana contra el price to beat. Si falta la barrera, dice sin dato. El cambio de 24h pasa a la franja de estadísticas, etiquetado 24h.
- El historial guarda y muestra el price to beat, el precio al decidir y el precio final, en la web y en el APK. El acierto en papel se calcula cuando ya hay ventanas resueltas con UP o DOWN.

## v2.5.2 — 2027-01-02

- El APK y el EXE piden el TWAP de Polymarket con la consulta que no se queda vacía al abrir la ventana, y leen Gamma sin la respuesta cacheada de 5 minutos.
- El price to beat oficial usa el priceToBeat de Gamma o el finalPrice de la ventana anterior. Si todavía no está, se reintenta cada poco.
- Un precio ausente o en cero ya no se muestra como $0.00. Queda el último valor bueno marcado como atrasado, o sin dato.

## v2.5.1 — 2027-01-02

- Desde el minuto 3 el lado público es UP si P(UP) experimental es al menos 0.5, y DOWN si es menor. La confianza es la probabilidad del lado elegido.
- La ventaja frente al ask y el modelo aprendido siguen midiéndose por dentro. Ya no eligen el UP o DOWN mostrado.
- Lectura Binance pinta en cuanto llegan las velas de 1 y 5 minutos, y reintenta si esas velas faltan.

## v2.5 — 2027-01-02

- Antes del minuto 3 la lectura es WAIT, sin confianza.
- A los 3:00 se bloquea UP o DOWN, el lado del modelo, con la confianza al lado. Ya no se muestra WAIT ni ABSTENERSE en esa casilla.
- La puerta interna sigue midiendo acierto, P&L después de $0.01 e intervalos. El historial puntúa la decisión pública mostrada.
- LEARN y Política y privacidad dicen que la decisión es la lectura del modelo, no una ventaja demostrada.
- Se mantienen el botón Acepto fijo y la mesa sin el gráfico.

## v2.4 — 2027-01-02

- Política y privacidad deja el botón Acepto fijo abajo en cualquier pantalla. El texto se desplaza encima y el botón no queda bajo la barra de navegación.
- Sale el panel del gráfico TradingView. Polymarket ocupa el espacio principal y Lectura Binance con Rango y flujo quedan al lado en escritorio y debajo en el teléfono.
- LEARN deja de explicar el gráfico y conserva el cambio por temporalidad.
- El resto de la mesa de v2.3 se mantiene.

## v2.3 — 2027-01-02

- La mesa de v2.1 se mantiene. El aviso de geobloqueo y la línea de comprobación salen del escritorio.
- Un punto verde indica que el precio en vivo o el price to beat coincide con Polymarket. Rojo: no coincide o falta el dato. La comparación sigue por dentro.
- Los avisos quedan en Política y privacidad, que se acepta una vez en cada aparato.
- La confianza solo aparece junto a UP o DOWN.
- Al cerrar cada ventana de cinco minutos, la lectura vuelve a WAIT en ese instante.

## v2.1 — 2027-01-01

- Vuelve la mesa de v1.11 en la web, el APK y el EXE: mismos paneles, indicadores, gráfico y colores.
- LEARN explica cada dato visible, con fuente, lectura y ejemplo.
- La primera pintura usa el último valor guardado. Si falta un dato, la casilla dice sin dato.
- Se mantienen la decisión desde el minuto 3, el modelo TWAP, las medidas en sombra, el libro desde el minuto 3, los post-mortems, el aprendizaje y la puerta pública cerrada.
- Política y privacidad se sigue aceptando una vez en cada aparato.
- La comisión de la cuenta interna sigue en $0.01 por cada $1.

## v2.0 — 2027-01-01


- La mesa pasa a Flutter, con una sola base para la web, Android y Windows. El diseño es el aprobado: azul marino, sin amarillo, Inter e IBM Plex Mono.
- La decisión pública es un solo bloque UP, DOWN o WAIT. No se decide antes de los 180 s. Al cerrar la ventana la lectura vuelve a WAIT.
- El modelo preentrenado se rehace solo con las 8.589 ventanas TWAP verificadas a los 180 s. Se retira el respaldo Binance.
- La comisión interna de titular es 0,01 USD por contrato de 1 USD.
- Política y privacidad se acepta una vez en cada aparato. Learn explica cada dato.
- El APK y el ZIP de Windows se publican en la release v2.0.
- Las ideas de TWAP final, fuente de precio y horizontes 15m/1h se guardan y se puntúan en sombra. Solo pueden cambiar UP o DOWN si abren la misma puerta pública.

## v1.11 — 2027-01-01

- Se reconstruyen las ventanas históricas con price to beat y resultado oficial, y se publica `model/pretrained.json`. El holdout no elige el bloqueo, el umbral ni la abstención. El informe `docs/backlearning.md` compara v1.10 en frío, v1.11 preentrenado y el favorito del mercado.
- `setup_env.py` crea o rota `.env` con una contraseña y un secreto de sesión nuevos. Rotar el secreto o `ADMIN_SESSION_VERSION` invalida las sesiones anteriores. `.env` sigue fuera de git.
- El colector usa plazos cortos, reintentos y un vigilante. Una ventana perdida se marca sin decisión y no cuenta para el acierto en vivo. `merge_windows.py` junta otra base sin duplicar `window_start`.

## v1.10 — 2027-01-01

- Al abrir `server.py` o la app Next, el colector y el modelo corren solos. `collect.py` sigue siendo opcional, y un arriendo en la base evita que dos procesos graben la misma ventana a la vez.
- Junto a ENVIAR COMENTARIO hay una pastilla con el número de ventanas recolectadas.
- En escritorio el gráfico ocupa el alto de la columna derecha, sin el hueco vacío que quedaba debajo.

## v1.09 — 2027-01-01

- Los titulares, dominios, calendario, historial y comentarios se escapan antes de pintarse. Un enlace solo se usa si es http o https.
- Mientras la recomendación pública sigue en ABSTENERSE, cada ventana guarda la apuesta en papel que el modelo habría tomado con el precio bloqueado. El umbral se evalúa con esas apuestas, así que puede abrirse cuando la muestra y los intervalos lo permiten.
- Los ticks siguen hasta los 180 s aunque la decisión ya esté bloqueada. El segundo de decisión se elige solo con apuestas en papel; si aún no hay suficientes, se mantiene 90 s.
- La base `data/5tc.sqlite3` de v1.08 se conserva. Al arrancar se añaden las columnas de la apuesta en papel y se rellenan las ventanas ya guardadas.

## v1.08 — 2026-12-31

- El registro de ventanas sigue en el servidor, sin navegador. En local, `python3 collect.py` graba y resuelve cada ventana en `data/5tc.sqlite3` y `data/5tc-paper.csv`.
- La app publicada sigue privada. El cron externo no entra. El proceso Next registra cada 3 segundos mientras permanece vivo, para poder bloquear la decisión dentro de los 3 minutos.
- Cada ventana tiene una sola decisión bloqueada. Se guarda la hora, el precio, los asks y la confianza, y el P&L usa solo ese registro.
- El price to beat sale de Gamma y el precio actual del historial TWAP público de Polymarket. La mesa muestra si ambos coinciden con esos valores. El socket público antiguo ya no entrega precios; PolyBolt pide credenciales que este paquete no incluye.
- Cada ventana resuelta guarda un post-mortem local, con historial y lecciones en la pantalla.
- Se compararon en walk-forward el precio del mercado, el score físico, mezclas y varias regresiones. El pronóstico queda anclado al mercado y solo añade un residuo pequeño aprendido con ventanas anteriores.
- La recomendación es selectiva: UP o DOWN solo si el margen tras comisión supera un umbral que baja al crecer la muestra. El panel muestra acierto en recomendadas, cobertura, P&L frente al mercado, tamaño de muestra e intervalos.
- La decisión permanece en ABSTENERSE hasta unas 3000 ventanas y hasta que esos intervalos dejen atrás el cero. El README explica cómo ejecutarlo en Windows y en Linux sin depender de la app publicada.

## v1.07 — 2026-12-31

- Los avisos de 500, 1.000 y 2.000 ventanas solo salen si `MILESTONE_WEBHOOK_URL` es una URL https configurada por el dueño. Si falta esa URL o el secreto, no se envía nada.
- `/api/cron/paper` exige `Authorization: Bearer` con `CRON_SECRET`.

## v1.06 — 2026-12-31

- La carga en frío deja de abrir el widget de TradingView, las noticias y el calendario a la vez que el precio, la barrera y el libro. El gráfico entra cuando la mesa ya se puede usar.
- El libro de Polymarket se actualiza por el WebSocket del CLOB. El REST queda de respaldo, y el TWAP se consulta cada 5 s. El histórico periódico pide solo las velas nuevas.
- Los trades y los mensajes del libro se pintan como máximo una vez por cuadro. La cuenta atrás sigue cambiando cada segundo, sin recalcular la decisión cuatro veces por segundo.
- `/api/news` responde al momento y consulta GDELT en segundo plano. `/api/twap` reutiliza la barrera unos segundos y pide Gamma en paralelo con la muestra Binance.
- El servidor local comprime JS, CSS y HTML, y lee `.env` junto a `server.py` sin pisar variables ya definidas. No se incluye un archivo `.env`.

## v1.05 — 2026-12-31

- La cuenta atrás de la ventana arranca al abrir la página y se actualiza cada segundo con el reloj del cliente, alineado al corte de 5 minutos. Sigue al volver a la pestaña.
- El precio, el price to beat y el resto de paneles se cargan en paralelo. La primera pintura no espera a Binance, Gamma, GDELT, el calendario ni TradingView.
- Las fuentes tipográficas ya no bloquean la hoja de estilos.

## v1.04 — 2026-12-31

- El price to beat queda al lado del precio actual, con el mismo tamaño y peso, y conserva la etiqueta de barrera oficial de Gamma o estimada.
- El registro en papel de la app publicada se graba y se resuelve en el servidor cada minuto, sin depender de un navegador abierto. El bucle del proceso y la ruta `/api/cron/paper` hacen ese trabajo.
- `GET /api/paper/stats` devuelve ventanas resueltas, acierto, Brier, tramos de calibración, P&L tras comisión y la primera y la última ventana. Exige la cabecera `X-Paper-Stats-Token`.
- El servidor local de Python pasa a 1.04 y expone la misma ruta de estadísticas.
- Cuando el papel resuelto llega por primera vez a 500, 1.000 o 2.000 ventanas, el servidor envía un aviso al webhook configurado. Cada hito se guarda y se reintenta con espera creciente si el envío falla.

## v1.03 — 2026-12-31

- La barrera usa el `priceToBeat` oficial que Polymarket publica en Gamma, con el `finalPrice` de la ventana anterior si el actual aún no aparece. Las consultas a Gamma llevan un parámetro variable porque la respuesta se cachea hasta 5 minutos.
- El precio actual sigue siendo una estimación Binance, etiquetada como tal. El socket público de precios de Polymarket ya no entrega Chainlink: el stream en vivo pasó a PolyBolt y exige credenciales CLOB y una clave Chainlink. No se inventa ese precio.
- El endpoint no documentado `crypto-price` no coincide con el `priceToBeat` de Gamma, así que no se usa como barrera de resolución.
- Libro Polymarket por WebSocket público del CLOB, con REST de respaldo, reconexión con espera creciente y nueva suscripción al cambiar la ventana de 5 minutos.
- WebSocket de Binance con varios hosts, espera creciente y etiqueta REST FALLBACK cuando el stream no abre.
- Calendario macro de EE. UU. desde XOOMAR, sin clave. Si la fuente falla, la pantalla queda vacía y no inventa eventos.
- GDELT: si no responde o devuelve 429, se conserva el último resultado válido o se muestra un vacío honesto, con espera antes de reintentar.
- Registro en papel persistente: acierto, Brier, tramos de calibración, P&L al ask tras comisión taker, meta de 2,000 ventanas y exportación CSV.
- El flujo de 5 minutos se acumula trade a trade, sin recorrer toda la cinta en cada pintado.
- La publicación usa un backend Next con las mismas rutas `/api`. El registro, los comentarios y las visitas quedan en Postgres cuando la app se publica. El panel publicado usa la sesión de Grok Bot, no una contraseña propia. En local, `python3 server.py` sigue siendo el arranque sin npm.
- La decisión visible sigue en ABSTENERSE: falta el TWAP Chainlink en vivo y la calibración fuera de muestra.

## v1.02 — 2026-12-31

- Barrera TWAP 60s estimada con velas Binance de 1s, marcada como no oficial. Si falla, respaldo con la apertura de 1 minuto.
- P(UP) usa esa barrera, la volatilidad y, en el último minuto, el promedio ya recorrido.
- Registro en papel por ventana: P(UP), asks, candidata, decisión y resultado Gamma cuando el mercado ya resolvió.
- Aviso de geobloqueo. Precios Polymarket al tick de 0.1¢. Error visible si falta el libro.
- Frescura: precio ≤ 5 s, vela 1m ≤ 90 s, libro con edad. El ticker REST se refresca cada 3 s para no bloquear en falso.
- VWAP de sesión con el histórico de 1m desde medianoche de Costa Rica. El cambio de 5/10/15/30/60 min usa la apertura de la vela de referencia.
- Polymarket V2 elige `positionIds` solo cuando `version` es v2. Correo de comentarios en segundo plano. `TRUST_PROXY` opcional.
- Móvil: una columna, texto de conexión siempre visible, mascota oculta cuando tapa la decisión, tipografía mínima legible.
- Paleta oscura con bordes cian y acentos verde, rojo, ámbar y violeta. La estructura de la mesa se mantiene.
- La lectura técnica de indicadores queda como contexto. La decisión visible sigue en ABSTENERSE.

## v1.01 — 2026-12-30

- P(UP) experimental según barrera Binance estimada, volatilidad de 1m y tiempo restante.
- Coste taker aproximado y cálculo de ventaja frente al ask; operación real bloqueada hasta calibración.
- Compatibilidad Polymarket Protocol V2 (`positionIds`) y V1 (`clobTokenIds`).
- Estado de conexión unificado, datos spot bloqueados con más de 5 s y actualización de la vista cada segundo.
- Mejoras de legibilidad móvil; personaje flotante oculto en pantallas pequeñas.
- Rate limit de comentarios y login por IP; rechazo de contraseña de ejemplo.
- Se conserva el motor de indicadores, gráfico, contexto, noticias, comentarios y panel administrativo.

**Límite:** la barrera se estima con Binance y no sustituye el TWAP oficial de Chainlink. Sin acceso a PolyBolt y sin calibración fuera de muestra, la página no habilita operaciones reales.

## v1.1.0 — 2026-12-30

Corrección de la auditoría de v1.0.0. No añade una probabilidad calibrada ni un resultado histórico.

- El score y la decisión de ejecución quedan separados. La decisión es `ABSTENERSE` o `VIGILAR`. No hay acción de compra. El EV se declara no calculable.
- Polymarket muestra ask, bid, mid, spread, tamaño, liquidez y el `feeSchedule` crudo. Ese esquema no se convierte a dólares.
- El slug usa el inicio unix alineado a 300 s del reloj de Binance. Si no hay sincronización, se avisa.
- El libro CLOB elige el mejor precio aunque el array venga desordenado, y conserva el tamaño de ese nivel.
- Funding, open interest y Fear & Greed salen del score y se quedan como contexto. El basis se etiqueta mark/index, no como si fuera el spot ni Chainlink.
- Las EMA de 5m, 15m y 1h se normalizan con el ATR de su propio timeframe.
- El momentum pasa a llamarse de 3 minutos, que es la ventana que ya se calculaba.
- El volumen de confirmación usa la última vela de 5m cerrada y su retorno, no el signo de un movimiento diminuto.
- Flujo y libro spot votan solo por encima de un notional mínimo y se etiquetan como Binance, no como precio ejecutable de Polymarket.
- El spread spot se muestra también en puntos básicos.
- RSI se colorea según aporte al momentum. Un RSI bajo ya no se pinta como compra.
- VWAP de sesión America/Costa_Rica, coherente con el reloj visible.
- Indicadores y retornos dejan fuera la vela abierta.
- La fecha GDELT `YYYYMMDDHHMMSS` ya no desplaza la hora un carácter.
- Caché con una sola petición en vuelo. Un error no se guarda; se puede reutilizar el último dato bueno y marcarlo atrasado.
- El admin exige `ADMIN_SESSION_SECRET` de al menos 32 caracteres. La contraseña ya no firma la cookie. Comparar contraseñas de distinta longitud no responde 500.
- El límite de comentarios se poda. `ALLOW_ANY_HOST` queda apagado por defecto.
- Pruebas nuevas del motor, del libro, de la sesión VWAP, del feed bloqueado y del secreto de admin.

## v1.0.0 — 2026-12-27

- Reforma total de MARKETDESK a 5TC, centrada exclusivamente en Bitcoin y ventanas UP/DOWN de 5 minutos.
- Una única pantalla con gráfico TradingView BTC/USDT, precio Binance en vivo, temporizador de mercado y panel Polymarket de solo lectura.
- Eliminados los 63 instrumentos y las secciones de mercados ajenos a BTC, junto con snapshots y módulos anteriores no utilizados.
- Conservada y reducida la biblioteca de fórmulas a EMA, SMA, RSI, MACD, ATR, Bollinger, ADX y VWAP.
- Añadido motor heurístico UP/DOWN/WAIT con score explícito, factores, umbrales y bloqueo por datos obsoletos o insuficientes.
- Añadidos cambios por periodo, rango de 24h, spread, flujo agresor, profundidad, funding, open interest, basis, Fear & Greed y noticias GDELT.
- Añadido backend Python con persistencia SQLite, métricas privadas, formulario de comentarios, filtro anti-spam y envío SMTP configurable a privacyarias@proton.me.
- Añadido panel privado de administración protegido por contraseña y cookie firmada.
- Nuevo README específico de 5TC, ejemplo de entorno y pruebas de regresión.
