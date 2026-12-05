# Cómo pedir feedback a un compañero

Tres caminos según cuánto esfuerzo puede hacer tu compañero. Abajo está el
mensaje listo para copiar y el cuestionario.

## Opción A — Instalación completa (feedback más valioso)

El compañero instala TrailCoach en su PC con **sus propios datos de Garmin**
(siguiendo `GUIA_COMPANEROS.md`). Es el único feedback que prueba el sistema de
verdad: sync, umbrales, cargas y dashboard con datos reales de otra persona.

- Esfuerzo: ~30-45 min la primera vez (la mayoría es esperar la descarga).
- Requiere: que pida su propia key de la Garmin Personal API (gratis).
- Ideal para: compañeros con ganas de cacharrear.

## Opción B — Ver tu dashboard en vivo (feedback de interfaz)

Si ambos usan Tailscale, puedes compartir tu nodo y el compañero abre tu
dashboard en su navegador viendo **tus datos**. Sirve para opinar de la
interfaz y de si se entienden las métricas, sin instalar nada.

- En Tailscale admin: compartes la máquina con su cuenta (botón Share).
- Él abre `http://<tu-ip-tailscale>:8000` — y tú arrancas el servidor con
  `--host 0.0.0.0` para esa sesión (luego vuelve a 127.0.0.1).
- Ojo: ve tus datos personales de salud. Solo con alguien de confianza.

## Opción C — Capturas o videollamada (feedback rápido)

Le muestras la app por videollamada compartiendo pantalla o le mandas
capturas. Cero instalación, pero el feedback es superficial.

## Mensaje listo para copiar (opción A)

> Hola! Estoy armando una app de análisis de entrenamiento para trail/running
> que corre en tu propio PC y lee los datos de tu Garmin (sueño, HRV, cargas,
> subidas repetidas, predicción de carrera...). Todo local, tus datos no se
> suben a ningún lado. ¿Te animas a probarla y decirme qué tal? Tarda unos
> 30-45 min la primera vez. Te paso la guía de instalación y cualquier cosa
> me escribes. Lo único que necesitas es pedir tu key gratuita de la API
> personal de Garmin (en la guía explica cómo).

## Qué pedirle que mire (cuestionario)

Pídele que responda esto después de unos días de uso:

**Instalación**
1. ¿Qué paso te costó más? ¿Algo que no se entendiera en la guía?
2. ¿Cuánto tardó la primera descarga de datos?

**Si se entiende**
3. Mirando "Qué significa hoy" sin saber nada del sistema: ¿entiendes qué te
   recomienda hacer hoy? ¿Qué métrica no se entiende?
4. ¿Las tarjetas con clic explican bien lo que significan?
5. ¿Hay algún número en el que NO confías o que contradice lo que sientes?

**Utilidad real**
6. ¿Qué pantalla abriste más de una vez? ¿Cuál no volviste a mirar?
7. ¿Te cambió alguna decisión de entrenamiento? (ej. descansar, hacer test)
8. ¿Qué es lo primero que le preguntarías al Coach IA?

**Comparación**
9. ¿Qué hace Garmin Connect/Strava mejor que esto? ¿Qué echas de menos?
10. ¿Lo seguirías usando una semana más? ¿Por qué sí o no?

## Cómo recoger las respuestas

Que te las mande por WhatsApp tal cual, o crea un Google Form con estas 10
preguntas si van a ser varios compañeros. Los puntos 3, 5 y 7 son los que más
información dan: un "no confío en este número" vale oro.
