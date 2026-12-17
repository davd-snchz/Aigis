# Investigación: VAD y detección de turno

> Ticket: #5 · Mapa: #1 · Fecha: 2026-12-17
>
> Pregunta: ¿qué opciones de VAD y de detección de fin de turno funcionan en español, en el navegador y en el servidor? Compara Silero VAD y Namo (texto) con detectores de audio (smart-turn) y con los de los frameworks de voz. ¿Cómo se implementa la Interrupción (cortar el TTS cuando el usuario habla) sin que la dispare el eco del propio asistente?

## TL;DR

| Pieza | Recomendación | Alternativas |
|---|---|---|
| VAD en el navegador | **Silero VAD (v5/v6) vía `@ricky0123/vad-web`** (MIT + ISC, ~2 MB, frames de 32 ms) | TEN VAD (WASM, más rápido, pero la licencia tiene una cláusula de no competencia con Agora) |
| VAD en el servidor | **Silero VAD** (paquete `silero-vad` con ONNX en CPU), solo si hace falta revalidar | — |
| Detector de fin de turno | **Smart Turn v3.2** (audio, 8 MB int8, BSD-2, ~90–92 % de acierto en español), en el **servidor** (CPU del 7700X) | Namo-Turn-Detector-v1-Spanish (texto, 135 MB, Apache-2.0); un detector híbrido que combine los dos |
| Interrupción | **PTT (v1): pulsar el botón corta el TTS**, sin problema de eco. **Manos libres:** AEC del navegador + filtro de software (duración mínima + palabras del STT) y modo semidúplex como red de seguridad | AEC en el servidor con señal de referencia (caro y frágil) |
| Descartados | LiveKit turn detector (licencia: solo dentro de LiveKit Agents) · TEN Turn Detection (7B, solo inglés y chino) | |

En el modo **push-to-talk** no hacen falta ni VAD ni detector de turno: el fin del turno lo marca soltar el botón. Como mucho, el VAD sirve para recortar los silencios del principio y del final antes del STT. Todo lo que sigue sobre VAD y turnos se aplica al modo **manos libres**.

---

## 1. VAD (detección de actividad de voz)

### 1.1 Silero VAD

- **Versión actual: v6.3 (2026-11-23), descrita como "More stable models".** v5.0 salió el 2024-06-27, v6.0 el 2025-08-25 y v6.2 el 2025-12-10. [Fuente: wiki de versiones](https://github.com/snakers4/silero-vad/wiki/Version-history-and-Available-Models)
- Pesa unos 2 MB y tarda menos de 1 ms por bloque de 30 ms o más en un hilo de CPU. Admite 8 y 16 kHz. Está entrenado con datos de más de 6000 idiomas, así que no depende del idioma y el español no le supone ningún problema. Se distribuye en JIT y ONNX. [Fuente: README](https://github.com/snakers4/silero-vad)
- **Licencia MIT.** [Fuente: LICENSE](https://github.com/snakers4/silero-vad/blob/master/LICENSE). El texto alternativo de una insignia del README dice "CC BY-NC 4.0", pero el fichero LICENSE y el propio texto del README dicen MIT.

### 1.2 Silero en el navegador: `@ricky0123/vad-web`

- Ejecuta Silero con ONNX Runtime Web (WASM). La API es `MicVAD.new({ onSpeechStart, onSpeechEnd(audio) })`, y `audio` llega como `Float32Array` a 16 kHz. Hay versiones para React (`vad-react`) y para Node. Versión en npm: 0.0.31, licencia ISC. [Fuente: repo](https://github.com/ricky0123/vad) · npm
- Trae los modelos `legacy` (por defecto), `v5` y `v6`, que se eligen con la opción `model`. **Conviene fijar `model: "v5"` o `"v6"`.** [Fuente: API](https://docs.vad.ricky0123.com/user-guide/api/)
- Funcionamiento: frames de 512 muestras (32 ms) con v5/v6, y una histéresis con dos umbrales. Valores por defecto: `positiveSpeechThreshold` 0,3, `negativeSpeechThreshold` 0,25, `redemptionMs` 1400, `preSpeechPadMs` 800 y `minSpeechMs` 400. Si un segmento dura menos de `minSpeechMs`, se descarta y se llama a `onVADMisfire`. [Fuente: algoritmo](https://docs.vad.ricky0123.com/user-guide/algorithm/)
- **`getStream`** permite pasar un `MediaStream` propio. Por defecto ya pide `echoCancellation`, `autoGainControl` y `noiseSuppression`. También están `onFrameProcessed`, que da la probabilidad de cada frame (útil para enseñar un indicador de voz en la UI), y `pause()`/`start()`. [Fuente: API](https://docs.vad.ricky0123.com/user-guide/api/)
- Uso en Aigis: con Smart Turn, `redemptionMs` tiene que bajar mucho, a unos 200 ms (ver §2.1). En la configuración por defecto, los 1400 ms hacen de detector de turno "tonto".

### 1.3 TEN VAD (alternativa)

- Es más ligero que Silero: unos 277 KB en la versión web y 306 KB en Linux, frente a unos 2,2 MB de Silero. Su RTF es más bajo (0,0086 frente a 0,0127 en un Xeon) y tiene WASM/JS oficial. El proyecto dice que detecta antes el paso de voz a silencio que Silero, pero es una medida propia. [Fuente: repo](https://github.com/TEN-framework/ten-vad)
- **La licencia es Apache-2.0 con condiciones añadidas:** no se puede desplegar "in a way that competes with Agora's offerings", y solo se permite usarlo en aplicaciones propias para los usuarios finales de uno. [Fuente: LICENSE](https://github.com/TEN-framework/ten-vad/blob/main/LICENSE). Para un asistente personal no supone un problema práctico, pero no es open source puro. La ganancia frente a Silero no compensa esa cláusula, así que queda como plan B si Silero corta tarde.

### 1.4 ¿VAD en el navegador o en el servidor?

- **En el navegador.** Así no se mandan silencios por la red, el indicador de voz de la UI responde al instante y funciona igual en el móvil, porque Silero en WASM es barato. Encaja con la idea de Q5 de hacer en el cliente lo que se pueda.
- En el servidor, el 7700X ejecuta Silero sin esfuerzo (menos de 1 ms por bloque en un hilo). Solo merece la pena repetir el VAD ahí si el STT corre en el servidor y se quiere una segunda opinión. No hace falta GPU ni ROCm.

---

## 2. Detección de fin de turno

Para saber si el usuario ha terminado, el VAD solo ve silencio. Un detector de turno decide si ese silencio es el final de la frase o solo una pausa ("pues quiero… eh…"). Hay dos enfoques:

### 2.1 Basado en audio: Smart Turn v3.2 (Pipecat / Daily) ← recomendado

- **Modelo:** el encoder de Whisper Tiny más un clasificador lineal, unos 8 M de parámetros. Viene en ONNX: `smart-turn-v3.2-cpu.onnx` (8,68 MB, int8) y `-gpu.onnx` (32,4 MB, fp32). **Licencia BSD-2-Clause.** Los pesos, los datos y el código de entrenamiento son abiertos. [Fuente: repo](https://github.com/pipecat-ai/smart-turn) · [HF](https://huggingface.co/pipecat-ai/smart-turn-v3/tree/main)
- **Entrada:** solo audio PCM mono a 16 kHz, hasta 8 s. Se le pasa **todo el turno actual**; si es más corto, se rellena con ceros al principio. No necesita transcripción, así que capta la entonación y no depende de que el STT haya terminado. [Fuente: repo](https://github.com/pipecat-ai/smart-turn)
- **Idiomas:** 23, entre ellos el español. **Acierto en español:** 86,7 % en v3.0, 90,1 % en v3.1 (8 MB) y 91,0 % en v3.1 (32 MB). En la tabla de v3.0 del anuncio, el español figura con 91,97 % (FP 4,48 %, FN 3,55 %), pero sobre otro conjunto de prueba. v3.2 (2026-01-07) reduce un 40 % los errores en respuestas cortas ("sí", "vale") y mejora con ruido de fondo, pero no publica cifras por idioma. [Fuentes: v3.1](https://www.daily.co/blog/improved-accuracy-in-smart-turn-v3-1/) · [v3](https://www.daily.co/blog/announcing-smart-turn-v3-with-cpu-inference-in-just-12ms/) · [v3.2](https://www.daily.co/blog/smart-turn-v3-2-handling-noisy-environments-and-short-responses/)
- **Latencia (preprocesado incluido):** 12,6 ms en un AWS c7a.2xlarge (Zen 4, la misma generación que el 7700X), 17,7 ms en 6 núcleos de Modal y 94,8 ms en un t3.medium. En GPU tarda entre 3 y 7 ms, pero en el 7700X no hace falta. Ajustes recomendados de ORT: ejecución secuencial, `inter_op=1` y `OMP_NUM_THREADS=1`. [Fuente](https://www.daily.co/blog/announcing-smart-turn-v3-with-cpu-inference-in-just-12ms/)
- **Integración recomendada por Pipecat:** el `stop_secs` del VAD va corto (0,2 s, el valor por defecto) y es entonces cuando se ejecuta Smart Turn. Si dice "incompleto", se sigue escuchando, y si el silencio llega a 3 s (`SmartTurnParams.stop_secs`) el turno se cierra igualmente. `max_duration_secs` es 8 y `pre_speech_ms` es 500. Si el usuario sigue hablando, se vuelve a ejecutar sobre el turno completo. [Fuentes: Pipecat docs](https://docs.pipecat.ai/server/utilities/smart-turn/smart-turn-overview) · [repo](https://github.com/pipecat-ai/smart-turn)
- **¿En el navegador?** No hay demo oficial ni paquete web. El ONNX de 8 MB es candidato razonable para onnxruntime-web, pero habría que reimplementar en JS la extracción de log-mel de Whisper. Es una hipótesis sin comprobar y merece un prototipo (`/prototype`) antes de comprometerse. **Recomendación:** en la primera versión manos libres, ejecutarlo en el servidor. El audio del turno se envía de todos modos y en el 7700X cuesta unos 15 ms.

### 2.2 Basado en texto: Namo Turn Detector v1 (VideoSDK)

- Hay un modelo específico, **`videosdk-live/Namo-Turn-Detector-v1-Spanish`**: DistilBERT multilingüe cuantizado, unos 135 MB, `model_quant.onnx`, **Apache-2.0**. Tarda menos de 12 ms. En español, sobre más de 1200 enunciados, da 86,71 % de acierto, 87,81 % de F1, 78,98 % de precisión y 98,88 % de recall. La entrada es **solo texto** (la transcripción) y la salida es binaria: fin de turno o no. [Fuente: model card](https://huggingface.co/videosdk-live/Namo-Turn-Detector-v1-Spanish)
- Ventaja: entiende la sintaxis ("quiero que me pongas…" está claramente incompleto). Inconvenientes: depende del STT, que añade latencia y arrastra sus errores, no oye la entonación, y su precisión del 79 % implica bastantes "fin de turno" prematuros.
- Encaja mejor con STT en streaming (resultados parciales). Si el STT va por bloques al final del turno, llega tarde para decidir.

### 2.3 Detectores de los frameworks

- **LiveKit turn detector.** El modelo multimodal (`v1`) se sirve en LiveKit Inference. `v1-mini` corre en local en CPU y ocupa entre 310 y 340 MB de RAM. El modelo de texto (Qwen2.5-0.5B, 396 MB) está deprecado. Cubre 14 idiomas, incluido el español. [Fuente](https://docs.livekit.io/agents/logic/turns/turn-detector). **Se descarta: la LiveKit Model License prohíbe usarlo "on a standalone basis or with any other frameworks" que no sean LiveKit Agents.** [Fuente: LICENSE](https://huggingface.co/livekit/turn-detector/blob/main/LICENSE)
- **TEN Turn Detection:** basado en Qwen2.5-7B, solo inglés y chino, con una licencia restrictiva como la de TEN VAD. **Se descarta.** [Fuente](https://github.com/TEN-framework/ten-turn-detection)
- **Pipecat:** su detector es Smart Turn (§2.1). Desde v0.0.102 es la estrategia de fin de turno por defecto. [Fuente](https://docs.pipecat.ai/server/utilities/smart-turn/smart-turn-overview)

### 2.4 Propuesta de cadena (manos libres)

```
navegador: mic (AEC on) → Silero VAD (vad-web, v5/v6, redemptionMs≈200)
   └─ al detectar silencio → envía el audio del turno (o lo va enviando en streaming)
servidor: Smart Turn v3.2 (CPU) → ¿completo?
   ├─ sí  → STT/LLM
   └─ no  → seguir escuchando; tope de silencio 2–3 s → cerrar el turno igualmente
```

Mejora opcional más adelante: si el STT da parciales, usar Namo-es como segunda señal, por ejemplo cerrar solo si los dos están de acuerdo, o si Smart Turn tiene alta confianza.

---

## 3. Interrupción sin que la dispare el eco

### 3.1 En push-to-talk (v1)

Es trivial: **pulsar el botón corta el TTS** (se vacía el buffer de audio y se cancelan el LLM y el TTS en curso). Como el micrófono no escucha mientras el asistente habla, no hay eco que resolver. Es otro buen motivo para empezar por PTT.

### 3.2 En manos libres: defensa en capas

1. **AEC del navegador.** `getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })`. Es lo que ya pide vad-web por defecto.
   - La especificación define `echoCancellation` como `true`, `false`, `"all"` o `"remote-only"`. `"all"` obliga a intentar quitar **todo el sonido que reproduce el sistema**. `"remote-only"` solo quita el audio que llega de `RTCPeerConnection`. Con `true`, cada navegador decide, pero tiene que cancelar al menos lo que cubre `"remote-only"`. [Fuente: W3C Media Capture](https://w3c.github.io/mediacapture-main/#dom-mediatrackconstraintset-echocancellation)
   - **Ojo:** antes, Chrome solo cancelaba el audio de pistas WebRTC, no el de Web Audio ni el de `<audio>` ([webrtc/samples#1243](https://github.com/webrtc/samples/issues/1243)). La función "Chrome-wide echo cancellation" (`chrome://flags/#chrome-wide-echo-cancellation`) traslada el AEC al proceso de audio y cancela más fuentes ([Chromium 40226380](https://issues.chromium.org/issues/40226380)). Hay fuentes de terceros que sitúan el modo `"all"` en Chrome 141, pero no lo he confirmado en una fuente primaria. **Cómo se comporte en Chrome y Firefox para Linux y en Safari para iOS hay que medirlo; no conviene suponerlo.**
   - Si Web Audio o `<audio>` no se cancelan bien, el recurso conocido es reproducir el TTS **como pista remota de un `RTCPeerConnection` en loopback** (dentro de la misma página), así el AEC lo usa como referencia.
   - En el móvil, el sistema aplica AEC de voz por hardware o software cuando una app captura con procesamiento de voz. Suele funcionar mejor que en un PC con altavoces, pero también hay que medirlo.
2. **Filtro de software antes de cortar** (lo que hacen los frameworks):
   - Pedir una duración mínima de voz con el asistente hablando, por ejemplo subir `minSpeechMs` o el umbral del VAD mientras suena el TTS. LiveKit lo llama `min_duration`. [Fuente](https://docs.livekit.io/agents/logic/turns/)
   - Pedir un mínimo de palabras reconocidas por el STT, por ejemplo 2 o 3. Así "vale" o "ajá", o un trozo de eco residual, no cortan. Pipecat lo hace con `MinWordsUserTurnStartStrategy(min_words=3)` y LiveKit con `min_words`. [Fuentes: Pipecat](https://docs.pipecat.ai/pipecat/fundamentals/interruptions.md) · [LiveKit](https://docs.livekit.io/agents/logic/turns/)
   - Tratar las **interrupciones falsas**: si el VAD saltó pero el STT no saca palabras, el TTS sigue donde iba. En LiveKit son `resume_false_interruption` y `false_interruption_timeout`. [Fuente](https://docs.livekit.io/agents/logic/turns/)
   - Variante más barata: **pausar** (bajar el volumen) el TTS en cuanto salta el VAD, y **cancelarlo** solo cuando se confirman las palabras.
   - Al cortar, guardar en el contexto del LLM solo lo que de verdad se llegó a decir, como hace Pipecat. [Fuente](https://docs.pipecat.ai/pipecat/fundamentals/interruptions.md)
3. **Semidúplex como red de seguridad:** silenciar el micrófono (o ignorar el VAD) mientras habla el asistente. Pipecat ofrece `AlwaysUserMuteStrategy` y `FirstSpeechUserMuteStrategy`. [Fuente](https://docs.pipecat.ai/pipecat/fundamentals/interruptions.md). Propuesta: que sea un ajuste ("permitir interrumpir por voz"), activado solo si el AEC del dispositivo pasa la prueba o si se usan auriculares.
4. **Modelos de barge-in** (mejora futura, no hace falta ahora): LiveKit Adaptive Interruption (86 % de precisión y 100 % de recall a 500 ms, según el propio fabricante) solo funciona en LiveKit Cloud o en modo dev con límites ([Fuente](https://livekit.com/blog/adaptive-interruption-handling)). Krisp VIVA es de pago. Ninguno sirve para un Aigis local.
5. **AEC en el servidor** (speexdsp o WebRTC APM con el TTS como referencia): se descarta de momento. El retardo entre el audio que el servidor genera y el que suena en el altavoz del cliente es variable, y en un móvil o en otro PC no se controla.

---

## 4. Hardware (Ryzen 7 7700X + RX 9060 XT)

- Silero VAD y Smart Turn v3.2 (int8) van holgados en **CPU**: menos de 1 ms y unos 13–18 ms respectivamente, según las referencias de Zen 4. **No usan la GPU**, que queda libre para el LLM, el STT y el TTS.
- Namo-es (unos 135 MB, ONNX cuantizado) también corre en CPU en menos de 12 ms.
- En el cliente, el único peso fijo es Silero en WASM (unos 2 MB más el runtime de onnxruntime-web).

## 5. Preguntas abiertas y pruebas sugeridas

1. **Prueba del AEC** en cada cliente objetivo (Chrome y Firefox en Linux, Chrome en Android, Safari en iOS): reproducir el TTS por altavoz y medir cuántos `onSpeechStart` falsos salen en 60 s, comparando `<audio>`, Web Audio y el loopback por `RTCPeerConnection`.
2. **Prototipo de Smart Turn en el navegador** (onnxruntime-web más log-mel en JS), si se quiere llevar el turno al cliente según Q5.
3. Medir Smart Turn v3.2 en español con la voz de David y frases típicas de Aigis (órdenes cortas y frases con pausas).
4. Decidir si el STT va en streaming (eso habilita Namo y el filtro de palabras mínimas en tiempo real). Depende del ticket del STT.
