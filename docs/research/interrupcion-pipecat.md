# Investigación: qué reglas de la Interrupción cubre Pipecat de serie

> Resuelve el ticket [#21](https://github.com/davd-snchz/Aigis/issues/21) del mapa [#1](https://github.com/davd-snchz/Aigis/issues/1). Fecha: 2026-12-19.
> Reglas de partida: resolución de [#10](https://github.com/davd-snchz/Aigis/issues/10). Encaje: resolución de [#12](https://github.com/davd-snchz/Aigis/issues/12) (reglas del dominio en processors propios).
> Fuente principal: el código de **Pipecat v1.19.0** (tag `v1.19.0`, commit `a354ccac`, publicado el 2026-12-18), clonado de [pipecat-ai/pipecat](https://github.com/pipecat-ai/pipecat). Las rutas son relativas a `src/pipecat/`. Además, [docs.pipecat.ai](https://docs.pipecat.ai). Lo que es deducción propia se marca como **(inferencia)**.

## Resumen

| # | Regla | Cobertura en v1.19.0 |
|---|---|---|
| 1 | Pausar al detectar voz y reanudar si es Interrupción falsa | **No cubierta.** No hay pausa de la reproducción. `MinWordsUserTurnStartStrategy` deja al asistente **seguir hablando** mientras decide. |
| 2 | Interrumpir mientras piensa, sin rastro, y unir al Turno anterior | **Parcial.** La cancelación y el "sin rastro" vienen de serie. La unión de los dos Turnos del usuario no: quedan como dos mensajes `user` seguidos. |
| 3 | Recorte por frase y marca de corte | **Recorte cubierto** (por frase ya reproducida entera). **La marca no**, pero se añade con poco código. |
| 4 | Control para callar por RTVI | **Casi cubierto.** No hay mensaje RTVI "interrumpir", pero `RTVIProcessor.interrupt_bot()` desde `on_client_message` lo resuelve en pocas líneas. |
| 5 | Filtrar el chain of thought | **Cubierto** con `NvidiaLLMService` (o copiando su lógica en una subclase de `OpenAILLMService`). Con `OpenAILLMService` a secas, solo si llama-server separa el razonamiento en `reasoning_content`. |

La única regla difícil es la **1**: exige tocar el transporte de salida, no basta con un processor intercalado.

---

## 1. Pausar y reanudar (Interrupción falsa)

**Qué hace Pipecat**

- Las estrategias de inicio de Turno deciden *cuándo* empieza el Turno del usuario. Al decidirlo, el agregador emite un `InterruptionFrame` si `enable_interruptions=True` (`turns/user_start/base_user_turn_start_strategy.py`, `BaseUserTurnStartStrategy.report_user_turn_started`). Antes de esa decisión no pasa nada en la salida.
- `MinWordsUserTurnStartStrategy` (`turns/user_start/min_words_user_turn_start_strategy.py`) cuenta palabras del STT (también las interinas, `use_interim=True`). Mientras el asistente habla exige `min_words`. Si no se alcanzan, llama a `trigger_reset_aggregation()` y descarta el texto. **No pausa nada: el asistente sigue hablando mientras decide**, y solo se corta cuando se llega al mínimo. La doc lo confirma: "A shorter transcript while the bot is speaking is discarded, so it doesn't reach the context" ([User turn strategies](https://docs.pipecat.ai/server/utilities/turn-management/user-turn-strategies)).
- La alternativa de serie para filtrar falsas interrupciones es `KrispVivaIPUserTurnStartStrategy`. Usa un modelo de Krisp (SDK aparte) para distinguir *backchannels*, pero tampoco pausa.
- **No existe pausa de la reproducción.** `FrameProcessorPauseFrame`/`FrameProcessorResumeFrame` (`frames/frames.py`) solo congelan la **cola de entrada** de un processor. En el transporte de salida (`transports/base_output.py`), el audio ya recibido pasa a la cola interna `MediaSender._audio_queue`, que consume una tarea propia (`_audio_task_handler`) a ritmo real. En `SmallWebRTCTransport`, `write_audio_frame` espera a que `RawAudioTrack` envíe cada trozo (`transports/smallwebrtc/transport.py`). Como el TTS suele ir más rápido que el tiempo real, casi toda la respuesta está ya en esa cola, y pausar la entrada del transporte no la detiene **(inferencia, por la lectura del código)**.
- `VolumeFrame` tampoco vale: se aplica "in order with the audio before it" (`frames/frames.py`), así que no es inmediato, y bajar el volumen no conserva la posición.
- El único corte disponible es `MediaSender.handle_interruptions`: vacía la cola (`_audio_queue.reset()`), sin vuelta atrás.

**Qué haría falta (processor/subclase propia)**

- Una **subclase del transporte de salida** (o de su `MediaSender`) con pausa y reanudación: detener el consumo de `_audio_queue` sin vaciarla, y reanudar donde iba. Hay otra opción: un processor justo antes del transporte que retenga el audio y lo suelte a ritmo real, de modo que la cola del transporte nunca acumule más de un trozo. Así, pausar ese processor pausa la voz. **(inferencia)**
- Una estrategia de inicio propia que, ante el VAD, emita "pausa" en vez de `InterruptionFrame`. Si el STT confirma el mínimo de palabras, emite la Interrupción real. Si no, emite "reanudar" y descarta el texto como ya hace `MinWords`.
- **Riesgos:** mientras está en pausa, el transporte emite `BotStoppedSpeakingFrame` tras `BOT_VAD_STOP_FALLBACK_SECS = 3` s sin audio (`base_output.py`). Eso afecta a `MinWords`, que vuelve a exigir una sola palabra, y al estado del cliente RTVI. Habrá que tenerlo en cuenta o suprimirlo. Además, el cliente WebRTC tiene su propio jitter buffer, así que la pausa llega con unos cientos de ms de retraso **(inferencia)**.

## 2. Interrumpir mientras piensa y unir al Turno anterior

**Qué viene de serie**

- **Cancelación:** el `InterruptionFrame` cancela la tarea del LLM y vacía el TTS y la salida (`FrameProcessor.broadcast_interruption`, `processors/frame_processor.py`). Un Turno de usuario que empieza mientras el asistente "piensa, habla o ejecuta una tool" se considera que lo interrumpe (`LLMUserAggregator._on_user_turn_started`, `processors/aggregators/llm_response_universal.py`).
- **Sin rastro:** el texto del asistente entra en el historial solo desde los `TTSTextFrame` que el transporte libera tras reproducir su audio (`LLMAssistantAggregator._handle_text`). Si no ha sonado nada, la agregación está vacía y `_add_aggregation_to_context` no escribe ningún mensaje `assistant`. El evento `on_assistant_turn_stopped` sí se dispara, con `content=""` e `interrupted=True`.
- **Excepción, las tool calls:** si el LLM ya emitió una tool call, el agregador escribe sus mensajes de función en el contexto (`_handle_function_call_in_progress`). Ver "Riesgos".

**Qué falta**

- **Unir los Turnos.** Cada Turno del usuario se escribe como un mensaje `{"role": "user"}` aparte (`LLMUserAggregator._push_aggregation`). Ni el agregador ni `OpenAILLMAdapter` funden mensajes consecutivos del mismo rol. Solo lo hacen los adaptadores de Anthropic, Gemini, Bedrock y Perplexity, por exigencia de esas APIs. Ocurre lo mismo dentro de un mismo Turno "reanudado" (`on_user_turn_resumed`): cada segmento que disparó inferencia se escribe por separado, y solo el evento `on_user_turn_stopped` lleva el texto unido (`_full_user_turn_aggregation`).
- **Qué haría el processor propio:** al cerrarse un Turno del usuario, si el último mensaje del contexto es `user` (sin `assistant` en medio), fundirlo con el anterior en uno solo. Puede hacerse con `LLMContext.set_messages`/`transform_messages` (`processors/aggregators/llm_context.py`) o con un `LLMMessagesTransformFrame`, antes de que se lance la inferencia. Lo más limpio parece una subclase de `LLMUserAggregator` que sobrescriba `_push_aggregation`. Es un método privado, así que cada actualización de Pipecat debe revisarlo **(inferencia)**.
- **Hay que desactivar `EmptyUserTurnConfig`.** Por defecto, `LLMUserAggregatorParams.empty_user_turn = EmptyUserTurnConfig()` (`turns/empty_user_turn.py`): si un Turno vacío interrumpe al asistente, Pipecat **añade un mensaje `developer`** ("The user may have said something…") y vuelve a lanzar el LLM. Eso choca con dos reglas de #10: "Pulsar sin hablar: sin Turno nuevo ni respuesta" y "sin mensajes de sistema aparte". Hay que pasar `empty_user_turn=None`.

## 3. Recorte del historial y marca de corte

**Recorte: cubierto.** Con un TTS sin marcas de tiempo por palabra (el caso de `OpenAITTSService` y de Qwen3-TTS), `TTSService._push_spoken_text` (`services/tts_service.py`) encola el `TTSTextFrame` de cada frase **detrás de su audio** ("if we are interrupted, the text is not added to the assistant context"). El transporte lo libera cuando ese audio ya ha sonado. Al interrumpir, `LLMAssistantAggregator._handle_interruptions` cierra el Turno con lo que ya había llegado. Matiz: la frase que se estaba diciendo al cortar **no entra**, aunque el usuario oyera la mitad. La granularidad es "frases terminadas", que es lo que #10 da por bueno.

**Marca de corte: no cubierta, pero sencilla.** `_trigger_assistant_turn_stopped` escribe el mensaje en el contexto y después dispara `on_assistant_turn_stopped` con `AssistantTurnStoppedMessage(interrupted=True, content=...)`. En ese manejador (o en un processor equivalente) basta con añadir "—" al último mensaje `assistant` del contexto. Si `content` está vacío (Interrupción mientras piensa), no hay nada que marcar. Para cumplir "sin rastro", lo correcto es no marcar **(inferencia)**. El cliente recibe además un mensaje RTVI `bot-interrupted` (`processors/frameworks/rtvi/models.py`, `BotInterruptedMessage`).

## 4. Control para callar desde RTVI

- No hay un mensaje RTVI de cliente "interrumpir". La doc de [RTVIProcessor](https://docs.pipecat.ai/server/frameworks/rtvi/rtvi-processor) no lo menciona. Solo `send-text`/`send-file` con `run_immediately` interrumpen, y lo hacen para meter texto nuevo, que no es lo que se quiere.
- Lo que sí hay: el mensaje genérico `client-message` llega como `RTVIClientMessageFrame` y como evento `on_client_message` (`RTVIProcessor._handle_client_message`, `processors/frameworks/rtvi/processor.py`). Además, `RTVIProcessor.interrupt_bot()` llama a `broadcast_interruption()`, la misma Interrupción que dispara la voz. Un manejador de unas pocas líneas (`if msg.type == "callar": await rtvi.interrupt_bot()`) cubre la regla.
- **Manos libres semidúplex:** `broadcast_interruption()` no depende de las estrategias de turno. El antiguo `allow_interruptions` ya no existe en v1.19.0, y `enable_interruptions=False` en las estrategias de inicio solo impide que **la voz** interrumpa. El control funciona igual. Para no escuchar al usuario mientras habla el asistente, existe `AlwaysUserMuteStrategy` (`turns/user_mute/`).
- Falta, por tanto, lo mismo que en la regla 3: la marca de corte y el "sin rastro". Son reglas compartidas, porque es la misma Interrupción.

## 5. Filtrar el chain of thought

- `OpenAILLMService` (`services/openai/base_llm.py`) solo pasa al TTS `delta.content` (y `delta.tool_calls`). **Ignora `reasoning_content`.** Si llama-server separa el razonamiento en ese campo, el filtro sale gratis, pero el razonamiento se pierde: ni historial ni observadores **(inferencia sobre la configuración de llama-server, sin verificar en este ticket)**. Si el modelo lo emite en línea dentro de `<think>…</think>`, **va al TTS y al historial**.
- `NvidiaLLMService` (`services/nvidia/llm.py`) es una subclase de `OpenAILLMService` con `base_url` configurable que hace justo esto. Lee `reasoning_content`/`reasoning` y un bloque `<think>` **inicial** con `TaggedLLMTextParser` (`utils/text/tagged_llm_text_parser.py`), y los convierte en `LLMThoughtStartFrame`/`LLMThoughtTextFrame`/`LLMThoughtEndFrame`. Esos frames no llegan al TTS, y `LLMThoughtStartFrame.append_to_context` vale `False` por defecto, así que tampoco llegan al historial. Siguen disponibles en el evento `on_assistant_thought`.
- **Recomendación:** usar `NvidiaLLMService` contra llama-server, o una subclase propia de `OpenAILLMService` que copie esas ~60 líneas para no depender del nombre "Nvidia" **(inferencia: no probado contra llama-server)**. Límite: `TaggedLLMTextParser` solo reconoce el pensamiento **al principio** de la respuesta. Un `<think>` a mitad de texto, por ejemplo tras una tool call, pasaría al TTS.

## Riesgos para las reglas de #10

1. **Interrupción falsa (regla 1):** es la única que exige tocar el transporte (`BaseOutputTransport.MediaSender`, con métodos privados), porque no hay pausa de la reproducción. Hay que cuidar el `BotStoppedSpeakingFrame` que salta a los 3 s de pausa. Conviene validarla con un prototipo antes de comprometerse.
2. **Turno vacío (PTT sin hablar):** el comportamiento por defecto de Pipecat la contradice (`EmptyUserTurnConfig`). Se arregla con `empty_user_turn=None`.
3. **Delegación:** `register_function(..., cancel_on_interruption=True)` es el valor por defecto (`services/llm_service.py`) y **cancela la tool al interrumpir**. Con `False`, Pipecat la trata como asíncrona: el LLM sigue sin esperar y el resultado entra luego como mensaje `developer`. Para la regla "la Interrupción nunca cancela trabajos delegados ya lanzados", el manejador de la tool debería lanzar el trabajo en el gestor de Delegaciones, fuera del pipeline, y esperarlo protegido (`asyncio.shield`). Así la cancelación del manejador no llega al trabajo **(inferencia)**. Las tool calls aún no ejecutadas sí se descartan con la Interrupción. Afecta a #14.
4. **Unir Turnos (regla 2)** y la **marca de corte (regla 3)** dependen de métodos privados del agregador (`_push_aggregation`) o del orden "escribe en el contexto y luego dispara el evento". Hay que revisar ambos en cada actualización de versión, como ya pide #12.

## Fuentes

- Pipecat v1.19.0 ([tag](https://github.com/pipecat-ai/pipecat/releases/tag/v1.19.0)): `turns/user_start/min_words_user_turn_start_strategy.py`, `turns/user_start/base_user_turn_start_strategy.py`, `turns/user_start/external_user_turn_start_strategy.py`, `turns/user_turn_strategies.py`, `turns/user_turn_controller.py`, `turns/empty_user_turn.py`, `turns/user_mute/always_user_mute_strategy.py`, `transports/base_output.py`, `transports/smallwebrtc/transport.py`, `processors/frame_processor.py`, `processors/aggregators/llm_response_universal.py`, `processors/aggregators/llm_context.py`, `processors/frameworks/rtvi/processor.py`, `processors/frameworks/rtvi/models.py`, `services/tts_service.py`, `services/openai/base_llm.py`, `services/nvidia/llm.py`, `services/llm_service.py`, `utils/text/tagged_llm_text_parser.py`, `frames/frames.py`, `CHANGELOG.md`.
- docs.pipecat.ai: [User turn strategies](https://docs.pipecat.ai/server/utilities/turn-management/user-turn-strategies), [RTVIProcessor](https://docs.pipecat.ai/server/frameworks/rtvi/rtvi-processor).
- Investigación previa: `docs/research/transporte-frameworks.md` (rama `research/transporte-frameworks`, #6).
