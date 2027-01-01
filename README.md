# 5TC v2.0 — Mesa BTC a 5 minutos

5TC muestra el mercado Bitcoin Up/Down de cinco minutos de Polymarket. No envía órdenes y no pide wallet.

Hay tres formas de usarlo:

- Android: descarga el APK de la [versión 2.0](https://github.com/Kuoiku/5TC/releases/tag/v2.0).
- Windows: descarga el ZIP de esa misma página.
- Web: la mesa publicada sigue recogiendo ventanas aunque cierres el navegador.

## Android

1. En el teléfono, abre la página de la versión 2.0 y descarga `5TC-android-v2.0.apk`.
2. Android puede bloquear la instalación. Entra en Ajustes y permite instalar aplicaciones de esa fuente, por ejemplo el navegador o Archivos. El nombre del menú cambia según el teléfono: “Instalar apps desconocidas” u “Orígenes desconocidos”.
3. Abre el archivo descargado y pulsa Instalar.
4. La primera vez, lee Política y privacidad y pulsa Acepto y entro.
5. La recogida de datos funciona mientras la app está abierta. Si cierras la app, Android detiene esa recogida. No hay un servicio en primer plano.

## Windows

1. Descarga `5TC-windows-v2.0.zip`.
2. Clic derecho, Extraer todo.
3. Abre `five_tc.exe`.
4. Si Windows SmartScreen dice que protegió el equipo, pulsa Más información y luego Ejecutar de todas formas. El aviso sale porque el ejecutable no está firmado con un certificado de pago.
5. Acepta la política la primera vez.
6. En Windows la app puede quedarse abierta y seguir leyendo el mercado.

## Cómo leer la mesa

- Precio en vivo y price to beat están uno al lado del otro, con el mismo peso.
- El punto verde indica que esos precios coinciden con Polymarket. El punto rojo indica que todavía no coinciden o falta un dato.
- La cuenta atrás llega al cierre de la ventana.
- La decisión es un solo bloque: UP, DOWN o WAIT. Antes de los 3:00 siempre es WAIT. Al cerrar la ventana vuelve a WAIT.
- La confianza solo aparece junto a UP o DOWN.
- Learn explica cada dato en español sencillo.

Si falta el price to beat, el precio en vivo o el ask, la decisión se queda en WAIT. No se inventa el dato.

## Qué hay detrás

La web publicada usa el backend Next y Postgres para recoger y aprender de forma continua. El APK y el EXE llevan el mismo motor en Dart y pueden funcionar solos. En el servidor, `collect.py` es opcional: el colector ya corre dentro de `server.py`.

El precio de resolución es el TWAP Chainlink BTC/USD de 60 segundos. El stream directo de Chainlink pide credenciales. 5TC usa el historial público que Polymarket publica para ese TWAP, y lo dice en Learn.

La comisión interna de titular es 0,01 USD por contrato de 1 USD.

## Desarrollo

```bash
python3 server.py
```

La mesa local queda en `http://127.0.0.1:8000` cuando existe `client/build/web`.

```bash
cd client
flutter pub get
flutter build web
flutter build apk
flutter build windows
```

Pruebas:

```bash
python3 -m unittest discover -s tests -q
node tests/test_learn.mjs
node tests/test_decide.mjs
cd brain && dart test
```

## Despliegue público

Pon la mesa detrás de HTTPS. En el servidor Python, deja `ALLOW_ANY_HOST` apagado y escribe en `ALLOWED_HOSTS` solo los nombres reales. El proxy inverso debe pasar el Host original y no exponer `model/`, `.json`, `.env` ni la base. La app publicada en Grok Build ya termina en HTTPS.

## Límites

- En Android la recogida se detiene al cerrar la app.
- Sin el stream Chainlink de pago, el precio en vivo es el historial TWAP público de Polymarket.
- Una ventaja en papel no es una orden.
- En el holdout TWAP, a los 180 s, el modelo no supera al favorito del mercado.
