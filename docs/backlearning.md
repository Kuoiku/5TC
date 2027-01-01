# Backlearning v1.11

Este informe describe la reconstrucción histórica, el entrenamiento walk-forward y la evaluación fuera de muestra. El holdout no se usó para elegir hiperparámetros, umbral, segundo de bloqueo ni política de abstención. Esas decisiones se tomaron solo con train y validación. Después se evaluó el holdout una sola vez.

## Qué se reconstruyó

Se listaron los eventos cerrados de la serie BTC Up/Down de 5 minutos en Gamma (`series_id=10684`). Entran al entrenamiento solo las ventanas con `eventMetadata.priceToBeat` y resultado oficial UP o DOWN.

| Conjunto | Ventanas | Desde (UTC) | Hasta (UTC) |
| --- | ---: | --- | --- |
| Reconstruidas | 89.835 | 2026-02-19 00:05 | 2027-01-01 16:00 |
| Train | 62.884 | 2026-02-19 00:05 | 2026-09-29 23:50 |
| Validación | 13.475 | 2026-09-29 23:55 | 2026-11-15 20:55 |
| Holdout | 13.476 | 2026-11-15 21:00 | 2027-01-01 16:00 |

El corte es cronológico: 70% train, 15% validación y el resto holdout. No hay mezcla aleatoria.

Ventanas verificadas, con las cuatro features, un fill y sin punto posterior al bloqueo:

| Bloqueo | Verificadas |
| --- | ---: |
| 0:00 | 47.584 |
| 1:00 | 89.273 |
| 1:30 | 89.285 |
| 2:00 | 89.302 |
| 3:00 | 89.328 |

En el segundo 90 faltó la probabilidad de mercado en 549 ventanas. Esas ventanas se excluyen. No se rellenan con 0,5.

## Fuentes

- Resultado y price to beat: Gamma, `priceToBeat` y `finalPrice`.
- Camino BTC: historial TWAP Chainlink de 60 s de Polymarket cuando sigue disponible (8.630 ventanas). Si ya no está, respaldo Binance BTCUSDT de 1 s (81.205 ventanas). Binance no es Chainlink.
- Probabilidad de mercado: último trade del token Up en `data-api.polymarket.com/v2/trades` con timestamp menor o igual al bloqueo. El libro no tiene historia y no se inventa.
- P&L: fill verificado, el último trade en o antes del bloqueo, o el primero dentro de los 15 s siguientes. No es un ask.
- Sigma: solo muestras con timestamp menor o igual al bloqueo, con hasta 15 minutos de historia previa. Hacen falta al menos 8 cierres de minuto, igual que en vivo.

Coincidencia del camino reconstruido con el resultado oficial, al cierre de la ventana:

- TWAP Polymarket: 8.630 / 8.630 = 100% (Wilson 95%: 99,96%–100%).
- Binance 1 s: 60.359 / 81.205 = 74,3% (Wilson 95%: 74,0%–74,6%).

El entrenamiento usa el resultado oficial, no el lado reconstruido. El camino solo alimenta spot y sigma antes del bloqueo.

## Features y fuga

Las cuatro features son las del modelo en vivo `residuo-sobre-mercado`:

1. Sesgo.
2. `logit(física) − logit(mercado)`. La física usa spot y sigma solo hasta el segundo de bloqueo. El mercado es el último trade en o antes de ese segundo.
3. Distancia del spot al price to beat ya publicado al abrir.
4. Segundos restantes / 300.

Comprobaciones:

- Ninguna feature usa el resultado ni `finalPrice`.
- Fugas detectadas: 0.
- Mercado ausente rellenado con 0,5: no.
- Asks inventados: no.
- La predicción de cada ventana usa pesos aprendidos solo con ventanas anteriores.

## Selección, sin tocar el holdout

La política se eligió solo en la validación walk-forward, por P&L medio tras comisión, con al menos 40 apuestas. Candidatos: apostar siempre, margen contra el fill, y umbrales de confianza 0,55 a 0,90, en los bloqueos 0, 60, 90, 120 y 180.

Política elegida: bloqueo a los 60 s, abstenerse si la confianza del modelo es menor que 0,90. P&L medio de esa política en validación: +0,0252 por fill.

El holdout no participó en esa elección.

## Holdout, una sola evaluación

Métrica principal: acierto de las decisiones bloqueadas. Las abstenciones no entran en el acierto y sí se informa la cobertura.

Sobre 13.428 ventanas verificadas del holdout a los 60 s, el modelo v1.11 en walk-forward bloqueó 724 decisiones.

| Modelo en el mismo holdout | Decisiones | Cobertura | Acierto | Wilson 95% | Bootstrap de bloques 95% | P&L medio tras comisión | IC del P&L | Bootstrap del P&L |
| --- | ---: | ---: | ---: | --- | --- | ---: | --- | --- |
| v1.10 en frío, pesos fijos | 694 | 5,17% | 95,10% | 93,23%–96,47% | 93,75%–96,58% | +0,0134 | −0,0064 a +0,0332 | −0,0043 a +0,0326 |
| v1.10 en frío, walk-forward solo en el holdout | 717 | 5,34% | 95,12% | 93,29%–96,47% | 93,53%–96,81% | +0,0151 | −0,0042 a +0,0344 | −0,0059 a +0,0369 |
| v1.11 preentrenado, pesos fijos | 751 | 5,59% | 94,67% | 92,83%–96,06% | 93,37%–96,34% | +0,0112 | −0,0082 a +0,0307 | −0,0047 a +0,0307 |
| v1.11 preentrenado, walk-forward en el holdout | 724 | 5,39% | 95,17% | 93,35%–96,50% | 93,64%–96,79% | +0,0160 | −0,0031 a +0,0351 | −0,0038 a +0,0365 |

El bootstrap es circular por bloques contiguos de 7 días UTC, 800 sorteos. Conserva la dependencia temporal dentro del bloque.

En esas mismas ventanas bloqueadas, el favorito del mercado acierta exactamente lo mismo y el modelo elige el mismo lado que el mercado en el 100% de los casos:

| Modelo | Acierto del modelo | Acierto del mercado en las mismas ventanas | Mismo lado que el mercado |
| --- | ---: | ---: | ---: |
| v1.10 en frío, pesos fijos | 95,10% | 95,10% | 100% |
| v1.10 en frío, walk-forward | 95,12% | 95,12% | 100% |
| v1.11 preentrenado, pesos fijos | 94,67% | 94,67% | 100% |
| v1.11 walk-forward | 95,17% | 95,17% | 100% |

El P&L medio selectivo es positivo en el punto estimado, pero el intervalo de Wilson/media y el bootstrap de bloques cruzan el cero. No queda demostrada una ventaja tras comisión.

Si se apuesta siempre, sin abstenerse, el holdout queda así:

| Bloqueo | Acierto v1.11 | Acierto del favorito | P&L medio v1.11 | P&L medio del favorito |
| --- | ---: | ---: | ---: | ---: |
| 0:00 | 59,13% | 58,70% | −0,0002 | −0,0045 |
| 1:00 | 68,59% | 68,54% | −0,0108 | −0,0112 |
| 1:30 | 72,89% | 72,83% | −0,0068 | −0,0075 |
| 2:00 | 75,76% | 75,88% | −0,0151 | −0,0137 |
| 3:00 | 83,26% | 83,32% | −0,0072 | −0,0063 |

A los 60 s el modelo y el mercado discrepan de lado solo en 134 de 13.428 ventanas (1,0%).

## ¿5TC supera al mercado?

No. En el mismo holdout, fuera de muestra y después de comisión, 5TC no supera al mercado de forma consistente.

El 95% de acierto de la política elegida es el acierto del propio favorito cuando el precio de mercado ya está en 0,90 o más. El modelo v1.10 en frío, que arranca pegado al mercado, obtiene el mismo resultado. El preentrenamiento v1.11 no mejora ese acierto ni cambia el lado respecto del mercado en las decisiones bloqueadas.

El objetivo de 75% de acierto global no se alcanza en el bloqueo elegido si se cuenta cada ventana verificada: ahí el acierto es 68,6%, igual que el mercado. El 75% aparece a los 2:00 y a los 3:00, cuando el favorito del mercado ya está en 75,9% y 83,3%. En esos minutos 5TC no va por delante del mercado.

## Modelo publicado

- Algoritmo: `residuo-sobre-mercado/1.11`
- Ventanas usadas en el ajuste final: 89.273, todas las verificadas a los 60 s, incluido el holdout, después de haber medido el holdout.
- Pesos: −0,000675, 0,00000974, 0,00000916, −0,000540
- SHA-256: `86dfaaa4c7c644c24ec2ec39957ba68cbefb6cdbd536db983d0a221e76350bb9`
- El aprendizaje en vivo sigue desde esos pesos.

Los pesos finales son muy pequeños. El pronóstico publicado sigue casi pegado al precio de mercado.

## Límites

- Antes de unos 29 días no hay camino TWAP de Polymarket. El respaldo Binance coincide con el resultado oficial solo en el 74,3% de esas ventanas.
- No hay historial del libro. El P&L usa fills, no asks.
- 507 ventanas no tienen trades guardados.
- La política selectiva cubre cerca del 5% del holdout. El 95% no es el acierto de todas las ventanas.
- Una ventaja en papel no es una orden.
