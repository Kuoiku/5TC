# 5TC v2.7.1 — Mesa BTC a 5 minutos

5TC muestra el mercado Bitcoin Up/Down de cinco minutos de Polymarket. No envía órdenes y no pide wallet.

La pantalla conserva los colores y los indicadores de v1.11. El gráfico TradingView ya no está. Por dentro se mantienen las reglas de v2.

Hay tres formas de usarlo:

- Android: descarga el APK de la [versión 2.7.1](https://github.com/Kuoiku/5TC/releases/tag/v2.7.1).
- Windows: descarga el ZIP de esa misma página. Hace falta Microsoft Edge WebView2, que ya viene en Windows 11 y en Windows 10 actualizado.
- Web: la mesa publicada sigue recogiendo ventanas aunque cierres el navegador. El interruptor BG de la página solo mantiene la lectura mientras la pestaña esté abierta.

## Android

1. En el teléfono, abre la página de la versión 2.7.1 y descarga `5TC-android-v2.7.1.apk`.
2. Android puede bloquear la instalación. Entra en Ajustes y permite instalar aplicaciones de esa fuente, por ejemplo el navegador o Archivos. El nombre del menú cambia según el teléfono: “Instalar apps desconocidas” u “Orígenes desconocidos”.
3. Abre el archivo descargado y pulsa Instalar.
4. La primera vez, lee Política y privacidad y pulsa Acepto. El botón queda fijo abajo.
5. El historial, el papel y el aprendizaje quedan guardados en el teléfono. Cerrar y volver a abrir la app no los borra.
6. El interruptor BG, arriba a la derecha, viene apagado. Encendido, Android muestra un aviso fijo y la app sigue recogiendo ventanas aunque la cierres o la minimices. Puede pedir permiso de notificaciones y de batería. Apagado, al cerrar la app no queda nada corriendo.

## Windows

1. Descarga `5TC-windows-v2.7.1.zip`.
2. Clic derecho, Extraer todo.
3. Abre `five_tc.exe`.
4. Si Windows SmartScreen dice que protegió el equipo, pulsa Más información y luego Ejecutar de todas formas. El aviso sale porque el ejecutable no está firmado con un certificado de pago.
5. Acepta la política la primera vez.
6. El historial, el papel y el aprendizaje quedan guardados en el equipo. Cerrar y volver a abrir la app no los borra.
7. Con BG encendido, cerrar la ventana deja 5TC en la bandeja y sigue recogiendo ventanas. Con BG apagado, cerrar la ventana termina la app.

## Cómo leer la mesa

- El precio en vivo y el price to beat salen de Polymarket y están uno al lado del otro, con el mismo peso.
- Un punto verde junto a cada precio indica que coincide con Polymarket. Rojo: no coincide o falta el dato.
- La cuenta atrás llega al cierre de la ventana.
- Antes del bloqueo la lectura es WAIT, sin confianza. Si el lado es muy claro, puede bloquearse antes de 3:00 y la caja marca anticipada con el minuto. Si no, a los 3:00 se bloquea UP o DOWN según P(UP) experimental: UP si es al menos 50%, si no DOWN. La confianza es la probabilidad de ese lado. Esa lectura no es una ventaja demostrada. La palabra grande de Lectura Binance muestra esa misma decisión.
- El porcentaje junto al precio en vivo es el movimiento de la ventana contra el price to beat. El cambio de 24h está en la franja de estadísticas, etiquetado 24h.
- Si falta un precio o un indicador, la casilla dice sin dato. No se inventa el número.
- LEARN explica cada panel: qué es, de dónde sale, cómo leerlo y un ejemplo.

## Qué se mantiene de v2

- Una decisión por ventana. Se bloquea a los 3:00, o antes si el lado es muy claro.
- Modelo reentrenado solo con ventanas verificadas por TWAP.
- Medidas en sombra: TWAP del minuto final, fuente de precio y horizontes de 5, 15 y 60 minutos.
- Libro guardado desde el minuto 3, post-mortems y aprendizaje continuo.
- La puerta interna sigue midiendo acierto, P&L después de $0.01 e intervalos. Ya no oculta el UP o DOWN público.
- `model/pretrained.json` no se sirve como archivo estático.

## Local

```bash
python3 server.py
```

Abre `http://127.0.0.1:8000`. `collect.py` es opcional: el colector ya corre dentro de `server.py`.

La publicación usa Next y lee las mismas rutas `/api`.

## Límites

El stream directo de Chainlink pide credenciales de pago. El precio en vivo es el historial TWAP de 60 segundos que publica Polymarket. GDELT puede no responder; en ese caso la mesa lo dice y no inventa titulares.
