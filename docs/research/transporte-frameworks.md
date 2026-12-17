# Investigación: transporte de audio y frameworks de voz

> Resuelve el ticket [#6](https://github.com/davd-snchz/Aigis/issues/6) del mapa [#1](https://github.com/davd-snchz/Aigis/issues/1). Fecha: 2026-12-17.
> Alimenta a [#11](https://github.com/davd-snchz/Aigis/issues/11) (qué corre en el cliente y qué en el servidor) y a [#12](https://github.com/davd-snchz/Aigis/issues/12) (framework u orquestador propio, y los puertos).
> Fuentes: documentación oficial, especificaciones W3C y el código fuente de cada proyecto (clonado el 2026-12-17). Lo que es deducción propia y no sale de una fuente se marca como **(inferencia)**; lo que no se ha podido comprobar, como **sin verificar**.

## Resumen

- **Transporte: WebRTC para el audio, con un canal de datos para los eventos.** WebSocket vale para prototipar en red local, pero la propia documentación de Pipecat lo reserva para "prototyping and controlled network environments". Además, la cancelación de eco del navegador solo está garantizada para el audio que llega por una `RTCPeerConnection`.
- **Framework: Pipecat, con `SmallWebRTCTransport`.** Es Python y BSD-2. Corre en un único proceso, sin servidor de medios aparte. Ya trae streaming LLM→TTS, Interrupción con cancelación real de tareas, push-to-talk mediante estrategias de turno "externas", y servicios intercambiables (LLM compatible con OpenAI, TTS por HTTP, Whisper, Silero, Smart Turn). Sus servicios encajan de forma natural como adaptadores.
- **LiveKit Agents queda descartado para este caso.** Exige desplegar aparte un servidor LiveKit (SFU en Go) con dominio y certificado de una CA reconocida. Varias de sus piezas buenas (interrupción adaptativa, el detector de turno `v1`) se sirven desde LiveKit Cloud, y sus modelos locales tienen una licencia propietaria que los ata al framework.
- **Otros**: TEN Framework tiene una licencia Apache 2.0 con cláusulas añadidas que prohíben ejecutarlo en dispositivos de usuario final. FastRTC está casi parado (último release en noviembre de 2025). Vocode está inactivo desde noviembre de 2024. Ninguno es una alternativa seria.
- **Orquestador propio**: es viable, pero obliga a reescribir lo que más cuesta: la señalización WebRTC con aiortc, el buffer de reproducción, la cancelación encadenada al interrumpir y la sincronización del historial con lo que el usuario llegó a oír. Lo que se ahorra en dependencias se paga en tiempo y en fallos como los que ya tiene `main.py` (§3.5 de `docs/estado-del-proyecto.md`).

---

## 1. WebSocket frente a WebRTC

### 1.1 Comparación

| Criterio | WebSocket (TCP) | WebRTC (UDP/RTP + DTLS-SRTP, canal de datos SCTP) |
|---|---|---|
| Latencia en LAN | Prácticamente igual a WebRTC **(inferencia)** | Baja |
| Latencia en Wi-Fi o datos móviles con pérdidas | TCP reenvía y bloquea por *head-of-line*: los picos de latencia se acumulan **(inferencia)** | RTP descarta paquetes tardíos; Opus y el jitter buffer del navegador están pensados para eso |
| Códec | Lo que envíes tú (normalmente PCM16 en crudo, ~256 kbit/s a 16 kHz) | Opus, negociado por el navegador. aiortc soporta "Opus / PCMU / PCMA" ([README de aiortc](https://github.com/aiortc/aiortc)) |
| Reproducción en el cliente | La escribes tú: AudioWorklet, buffer y vaciado del buffer al interrumpir | La hace el navegador: basta con un `<audio>` con la pista remota |
| Cancelación de eco (AEC) | No garantizada para el audio que reproduces con Web Audio (ver 1.2) | Garantizada por la especificación para el audio remoto de una `RTCPeerConnection` |
| NAT / acceso fuera de casa | Basta con un puerto TCP/HTTPS (o una VPN) | En LAN no hace falta nada. Entre redes distintas hacen falta STUN y, con NAT estrictos, TURN ([doc de SmallWebRTC](https://docs.pipecat.ai/server/services/transport/small-webrtc)) |
| HTTPS | Necesario en los dos casos: `getUserMedia()` solo existe en contextos seguros (HTTPS, `file://` o `localhost`) ([MDN](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)). La doc de SmallWebRTC lo repite: "In production, WebRTC applications must run over HTTPS." | (igual) |
| Complejidad en el servidor | Mínima (FastAPI + `websockets`) | Señalización offer/answer más aiortc. Pipecat ya trae un `request_handler` para esto (`src/pipecat/transports/smallwebrtc/request_handler.py`) |
| Móvil | Funciona en cualquier navegador | WebRTC está en todos los navegadores móviles actuales, y Pipecat tiene SDK cliente para iOS, Android y React Native ([doc de clientes](https://docs.pipecat.ai/client/introduction)) |

Postura de los propios frameworks:

- Pipecat: "WebSocket transports are best suited for prototyping and controlled network environments", y para producción "we recommend WebRTC-based transports for more robust network handling, NAT traversal, and media optimization" ([doc del WebSocket transport](https://docs.pipecat.ai/server/services/transport/websocket-server)). Además, `WebsocketServerTransport` admite un solo cliente a la vez y está obsoleto desde la 1.4.0; la alternativa vigente es el transport WebSocket sobre FastAPI (`transports/websocket/fastapi.py`).
- OpenAI Realtime sigue el mismo patrón: el navegador se conecta por WebRTC y el servidor por WebSocket ("connects over WebRTC in the browser or WebSocket on the server", [guía Realtime](https://developers.openai.com/api/docs/guides/realtime)).

### 1.2 Cancelación de eco: el argumento que decide

La especificación W3C de Media Capture define así `echoCancellation` ([mediacapture-main](https://w3c.github.io/mediacapture-main/#dom-mediatracksupportedconstraints-echocancellation)):

- `"remote-only"`: "MUST attempt to remove the sound from incoming audio MediaStreamTracks sourced from WebRTC RTCPeerConnections".
- `"all"`: "MUST attempt to remove all sound being played by the system".
- `true` (el valor por defecto en la práctica) "MUST attempt to cancel at least as much as" `remote-only` y solo "SHOULD attempt to cancel as much as" `all`.

Es decir, lo único garantizado es cancelar el audio que llega por WebRTC. Chrome añadió los modos `all` y `remote-only` con un Intent to Ship para la versión 141 en todas sus plataformas ([blink-dev](https://www.mail-archive.com/blink-dev@chromium.org/msg14471.html)). Que `"all"` funcione de verdad con audio de Web Audio en cada navegador móvil (Safari en iOS sobre todo) está **sin verificar**.

Consecuencias para Aigis:

- **Push-to-talk (primera versión):** el micro solo está abierto mientras se pulsa, y pulsar ya interrumpe al asistente. El eco casi no importa, así que con WebSocket bastaría **(inferencia)**.
- **Manos libres (después):** la Interrupción por voz exige que el asistente no se oiga a sí mismo. Con WebRTC la AEC del navegador lo resuelve de serie. Con WebSocket dependes de `"all"`, que no está garantizado, o de una AEC propia. Elegir WebRTC desde el principio evita tener que migrar más adelante.

### 1.3 Acceso desde fuera de casa (afecta a "Seguridad del acceso", aún sin especificar en el mapa)

- En la LAN, SmallWebRTC no necesita servidores ICE ("ICE servers are optional for local network development").
- Fuera de casa, la opción más sencilla es una VPN tipo WireGuard o Tailscale: el móvil "está" en la LAN y no hace falta TURN **(inferencia; sin verificar con Tailscale + aiortc)**. La alternativa es abrir puertos y montar STUN/TURN (por ejemplo coturn).
- El HTTPS hace falta en cualquier caso para usar el micro desde otro dispositivo que no sea `localhost`.

---

## 2. Frameworks

### 2.1 Pipecat

| Aspecto | Datos |
|---|---|
| Repo / licencia | [pipecat-ai/pipecat](https://github.com/pipecat-ai/pipecat), BSD-2-Clause, ~17.9k estrellas. Lo mantiene Daily. |
| Madurez | 1.0.0 el 2026-04-14, v1.18.0 el 2026-12-05 (CHANGELOG). Saca una versión menor cada 2 semanas aproximadamente y su API cambia a menudo (`WebsocketServerTransport` obsoleto en 1.4, parámetros de turno renombrados…). **Hay que fijar la versión.** |
| Lenguaje | Python asyncio. Su núcleo es ligero (aiohttp, numpy, openai, onnxruntime, pydantic…; ver `pyproject.toml`). |
| Arquitectura | Un `Pipeline` encadena `FrameProcessor`s por los que pasan `Frame`s. Hay dos carriles: los `SystemFrame` tienen prioridad, y los frames de datos y control van en cola y en orden ([doc Pipeline](https://docs.pipecat.ai/guides/learn/pipeline)). |
| Transportes | `smallwebrtc` (aiortc, P2P, sin servidor de medios), `websocket` (FastAPI), `local` (PyAudio, útil para probar en el PC), `daily`, `livekit` y otros (`src/pipecat/transports/`). |
| Cliente | SDKs JS, React, React Native, iOS, Android y C++ que hablan RTVI, "an open protocol for real-time AI inference" ([doc clientes](https://docs.pipecat.ai/client/introduction)). Hay paquetes de transporte web para `small-webrtc`, `websocket`, `daily` y `livekit` ([pipecat-client-web-transports](https://github.com/pipecat-ai/pipecat-client-web-transports)). RTVI incluye mensajes `send-text` y `client-message` (`processors/frameworks/rtvi/spec`), así que el cliente puede mandar texto o eventos propios, como "PTT soltado". |
| Streaming LLM→TTS | Nativo: el LLM emite tokens y el TTS los agrega por frases (agregador de texto con `sentencex`). |
| Interrupción | `InterruptionFrame` es un `SystemFrame` que se difunde aguas arriba y aguas abajo. Cada processor **cancela la tarea en curso y vacía su cola**, y conserva solo los frames marcados como no interrumpibles (`processors/frame_processor.py`, `_start_interruption`). Esto es justo lo que le falta a `main.py` (R1–R4 del estado del proyecto). |
| Turnos / push-to-talk | Las estrategias de inicio y fin de turno son configurables (`src/pipecat/turns/`): VAD, transcripción, Smart Turn, timeout, clasificador por LLM y **`ExternalUserTurnStartStrategy` / `ExternalUserTurnStopStrategy`**, que delegan la decisión en otro componente. Esto encaja con push-to-talk sin detector de turno. La plantilla de UI de su CLI ya trae un control con `mode: "toggle" \| "push-to-talk"` (`cli/templates/client/.../user-audio-control.tsx`). |
| Detección de turno | Smart Turn v3 corre en local con ONNX en CPU, es BSD-2 y soporta 23 idiomas, **incluido el español** ([smart-turn](https://github.com/pipecat-ai/smart-turn), [doc](https://docs.pipecat.ai/server/utilities/smart-turn/smart-turn-overview)). Está en el núcleo, no hace falta un extra. Su comparación con Namo es tema del ticket #5. |
| Modelos locales | **LLM**: `OpenAILLMService(base_url=…)` u `OLLamaLLMService` contra cualquier servidor compatible con OpenAI, así que vale `llama-server` de llama.cpp con ROCm o Vulkan. **TTS**: `OpenAITTSService(base_url=…)` pide `response_format: "pcm"` en streaming (`services/openai/tts.py:274-300`), y el servidor `qwentts.cpp` actual devuelve justo eso: "pcm streams s16le 24 kHz mono chunked" (`~/qwentts.cpp/src/tts-server.h:21-23`). Que ambos encajen sin cambios está **sin verificar** (nombres de `voice`/`model`). También hay servicios Kokoro, Piper (local y HTTP) y XTTS. **STT**: `WhisperSTTService` usa faster-whisper (CTranslate2), que en AMD corre en CPU; sobre ROCm **sin verificar**. Hay alternativa MLX, solo para Apple. Escribir un STT propio es sencillo: basta heredar de `SegmentedSTTService` e implementar `run_stt(audio: bytes)`. **VAD**: Silero integrado. |
| Encaje con puertos y adaptadores | Bueno. `STTService`, `LLMService` y `TTSService` son de hecho puertos, y cada servicio es un adaptador. Para ser independiente del framework se puede envolver el pipeline detrás de un puerto propio, o aceptar Pipecat como "infraestructura" y escribir los adaptadores como servicios de Pipecat **(inferencia; lo decide #12)**. |
| Delegación por MCP | Incluye `services/mcp_service.py` y ejemplos en `examples/mcp`. |

### 2.2 LiveKit Agents

| Aspecto | Datos |
|---|---|
| Repo / licencia | [livekit/agents](https://github.com/livekit/agents), Apache-2.0 (v1.9.4, 2026-12-16). Necesita un [LiveKit server](https://github.com/livekit/livekit), también Apache-2.0. |
| Topología | Cliente ↔ **LiveKit server (SFU)** ↔ worker de agente en Python que entra en una "room". Son dos procesos/servicios como mínimo. En local, `livekit-server --dev` escucha en `127.0.0.1:7880`, con `--bind 0.0.0.0` para la LAN ([doc local](https://docs.livekit.io/transport/self-hosting/local/)). |
| Producción autoalojada | Requiere un dominio y un certificado firmado por una CA de confianza: "self-signed certs do not work here". TURN/TLS en el 443, rango UDP 50000–60000 y Redis recomendado ([doc deployment](https://docs.livekit.io/transport/self-hosting/deployment/)). Es demasiado para un solo usuario en casa **(inferencia)**. |
| Push-to-talk | `turn_detection="manual"` más `session.interrupt()`, `clear_user_turn()` y `commit_user_turn()` ([doc turns](https://docs.livekit.io/agents/build/turns/)). |
| Interrupción | Pausa al agente cuando detecta voz y **recorta el historial a lo que el usuario oyó realmente**. El modo `"adaptive"` (ML) se sirve desde LiveKit Inference: `inference/interruption.py` pide `LIVEKIT_API_KEY` y una URL de inferencia. En local queda el modo `"vad"`. |
| Detector de turno | Soporta español. El `v1` multimodal se sirve en LiveKit Inference. El `v1-mini` corre en CPU y ocupa ~310–340 MB ([doc turn detector](https://docs.livekit.io/agents/logic/turns/turn-detector/)). **Licencia**: los modelos están bajo la *LiveKit Model License*: "you can only use them together with the LiveKit Agents framework" (`MODEL_LICENSE`). |
| Modelos locales | El plugin `openai` acepta `base_url` en LLM, STT y TTS, y además tiene `with_ollama()`. Hay Silero. No hay ningún plugin de Whisper local en `livekit-plugins/`: el STT local tendría que ir detrás de un servidor compatible con OpenAI. |
| Valoración | Es el más completo para telefonía y para escalar, pero su centro de gravedad es LiveKit Cloud. Para un único usuario y un único PC añade un servidor de medios y licencias de modelos que no aportan nada. |

### 2.3 Otros

| Proyecto | Estado (GitHub API, 2026-12-17) | Por qué no |
|---|---|---|
| [TEN Framework](https://github.com/TEN-framework/ten-framework) (Agora) | Activo (0.11.77, 2026-11-24) | La licencia es Apache 2.0 **con condiciones añadidas**: "You may not (i) host the TEN Framework … on any End User devices, including … mobile terminal devices", y prohíbe competir con Agora (`LICENSE`). Además, su núcleo no está en Python. |
| [FastRTC](https://github.com/gradio-app/fastrtc) (Gradio) | MIT. Último release 0.0.34 (2025-11-24); commits sueltos en 2026 | Casi parado y todavía en 0.0.x. |
| [vocode-core](https://github.com/vocodedev/vocode-core) | MIT. Último push 2024-11-15 | Inactivo. |
| [huggingface/speech-to-speech](https://github.com/huggingface/speech-to-speech) | Apache-2.0, v1.1.0 | Es una pipeline de demostración, no un framework con transporte de cliente ni con Interrupción **(inferencia por su alcance; no se ha auditado el código)**. |
| [aiortc](https://github.com/aiortc/aiortc) | BSD-3, 1.17.x | No es un framework, sino la pieza WebRTC en Python sobre la que se apoya SmallWebRTC. Sería la base de un orquestador propio. |

---

## 3. Qué se gana y qué se pierde

### 3.1 Adoptar Pipecat

**Se gana**
- Transporte WebRTC (servidor y SDKs cliente) resuelto, con AEC del navegador.
- Interrupción con cancelación real de tareas en todos los eslabones, y streaming LLM→TTS por frases.
- Push-to-talk (estrategias externas) y manos libres (Silero + Smart Turn) con el mismo pipeline. El toggle consiste en cambiar las estrategias de turno.
- Métricas de latencia por servicio (`stt_latency.py`, observers), útiles para el ticket de benchmarks.
- Una comunidad grande y activa, y adaptadores ya hechos para pasar a otros modelos.

**Se pierde / riesgos**
- Una API que cambia cada dos semanas: hay que fijar la versión y leer el CHANGELOG al actualizar.
- El modelo mental "frames + processors" invade el dominio si no se encapsula. La decisión de dónde va la frontera es de #12.
- Si #11 decide hacer el STT en el cliente, al servidor le llega texto en vez de audio, y parte del valor de Pipecat (VAD/STT/turnos en servidor) se pierde. El transporte y la Interrupción siguen siendo útiles **(inferencia)**.
- faster-whisper no aprovecha la GPU AMD. Hará falta un servicio STT propio (ONNX como el actual, whisper.cpp con Vulkan, etc.). Es poco trabajo gracias a `SegmentedSTTService`.

### 3.2 Orquestador propio (FastAPI + aiortc o WebSocket)

**Hay que escribir:** la señalización WebRTC, el manejo de pistas en aiortc, el reenmuestreo, el troceo por frases, una cola de reproducción cancelable, la propagación de la Interrupción a LLM, TTS y reproducción, la sincronización del historial con lo que se llegó a oír, el protocolo de eventos cliente↔servidor y el cliente web y móvil. **Se gana** control total y cero dependencias de framework. Es el camino que ya se intentó con `main.py`, y la mayoría de sus fallos (§3.5 del estado del proyecto) están en justo esa parte.

### 3.3 Recomendación

1. **Transporte:** WebRTC con `SmallWebRTCTransport` de Pipecat. El canal de datos (RTVI) lleva los eventos de push-to-talk, el texto y el estado. Se puede usar el transport WebSocket de FastAPI solo como plan B o para pruebas.
2. **Framework:** adoptar Pipecat, con la versión fijada. Los adaptadores de modelos (Whisper ONNX o el STT que salga de la investigación, llama.cpp por `base_url`, qwentts.cpp por `OpenAITTSService` o un servicio propio, Silero y Smart Turn) se escriben como servicios de Pipecat. El núcleo de dominio (Persona, Delegación, configuración de adaptadores) queda fuera del pipeline.
3. **Push-to-talk v1:** el cliente silencia o activa el micro y envía `client-message` al pulsar y soltar. En el servidor, `ExternalUserTurnStartStrategy` y `ExternalUserTurnStopStrategy` (o un processor que emita `UserStartedSpeakingFrame`/`UserStoppedSpeakingFrame`). Pulsar mientras habla el asistente emite la Interrupción.
4. **Acceso remoto:** HTTPS en la LAN y una VPN para salir de casa antes que TURN. Se detalla en el ticket de seguridad.
5. **Siguiente paso para validar:** un prototipo mínimo (el ejemplo `examples/transports/transports-small-webrtc.py` con `OpenAILLMService` apuntando a `llama-server` y `OpenAITTSService` apuntando a `qwentts.cpp`) desde el móvil en la LAN. Hay que medir la latencia hasta el primer audio y comprobar la Interrupción.

## Fuentes

- Pipecat: [repo](https://github.com/pipecat-ai/pipecat) (código en `main` a 2026-12-17: `transports/`, `turns/`, `processors/frame_processor.py`, `services/openai/tts.py`, `services/whisper/stt.py`, `pyproject.toml`, `CHANGELOG.md`); docs: [SmallWebRTC](https://docs.pipecat.ai/server/services/transport/small-webrtc), [WebSocket](https://docs.pipecat.ai/server/services/transport/websocket-server), [Pipeline](https://docs.pipecat.ai/guides/learn/pipeline), [Clientes](https://docs.pipecat.ai/client/introduction), [Smart Turn](https://docs.pipecat.ai/server/utilities/smart-turn/smart-turn-overview); [smart-turn](https://github.com/pipecat-ai/smart-turn); [pipecat-client-web-transports](https://github.com/pipecat-ai/pipecat-client-web-transports).
- LiveKit: [agents](https://github.com/livekit/agents) (`MODEL_LICENSE`, `voice/turn.py`, `inference/interruption.py`, `livekit-plugins/`); docs: [turns](https://docs.livekit.io/agents/build/turns/), [turn detector](https://docs.livekit.io/agents/logic/turns/turn-detector/), [self-hosting local](https://docs.livekit.io/transport/self-hosting/local/), [deployment](https://docs.livekit.io/transport/self-hosting/deployment/).
- W3C [Media Capture and Streams, `echoCancellation`](https://w3c.github.io/mediacapture-main/#dom-mediatracksupportedconstraints-echocancellation); [Intent to Ship echoCancellationMode (blink-dev)](https://www.mail-archive.com/blink-dev@chromium.org/msg14471.html); [MDN getUserMedia](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia).
- [OpenAI Realtime guide](https://developers.openai.com/api/docs/guides/realtime).
- [aiortc](https://github.com/aiortc/aiortc), [TEN Framework LICENSE](https://github.com/TEN-framework/ten-framework/blob/main/LICENSE), [FastRTC](https://github.com/gradio-app/fastrtc), [vocode-core](https://github.com/vocodedev/vocode-core), [speech-to-speech](https://github.com/huggingface/speech-to-speech): metadatos de la GitHub API (licencia, último release o push) a 2026-12-17.
- Local: `~/qwentts.cpp/src/tts-server.h` (formato `pcm` en streaming).
