# Pipecat es el esqueleto del Bucle de voz; el único puerto propio es el Agente delegado

El Bucle de voz se monta sobre Pipecat, con la versión fijada (`==`). Cada actualización va en su propio commit, después de revisar el changelog. Los puertos de las etapas de modelo y del transporte son los de Pipecat: `STTService`, `LLMService`, `TTSService`, `VADAnalyzer`, `BaseTurnAnalyzer` y `SmallWebRTCTransport`. Cada modelo es un adaptador en esos puertos: el servicio de Pipecat tal cual si el servidor del modelo habla un protocolo que ya cubre (p. ej. OpenAI) y, si no, una subclase propia del servicio base. No envolvemos Pipecat en puertos nuestros.

El único puerto propio es el **Agente delegado**: `async ejecutar(encargo) -> Resultado`, cancelable con la cancelación de asyncio y sin progreso intermedio. Por encima va un módulo nuestro, el gestor de Delegaciones, que lleva los estados de los trabajos, la bandeja de avisos y las tools que ve el LLM. La Persona no es un puerto: son datos de configuración para el LLM y el TTS. El historial es el contexto de Pipecat.

Las reglas del dominio que Pipecat no trae de serie (la marca de corte en el historial, la Interrupción falsa, unir lo nuevo al Turno anterior, el filtro del chain of thought y el control para callar) van en *FrameProcessors* propios dentro de la pipeline, nunca dentro de los adaptadores. Los eventos entre cliente y servidor viajan por RTVI, con mensajes propios donde no llegue. Los tests montan el Bucle de voz completo con adaptadores falsos en cada puerto.

## Considered Options

- **Orquestador propio con asyncio y aiortc.** Se descarta porque obliga a reescribir justo lo más difícil: la señalización WebRTC, la cancelación encadenada al interrumpir, la cola de reproducción cancelable y la sincronización del historial con lo que se llegó a oír. Es la parte en la que falla el `main.py` actual (#6).
- **Puertos propios con Pipecat como un adaptador más**, detrás de un puerto "Bucle de voz". Aislaría el código de los cambios de la API de Pipecat, que publica versión cada ~2 semanas. Se descarta porque cada puerto propio tendría un solo adaptador, es decir, una costura hipotética, y duplicaría los contratos de Pipecat (frames y cancelación). Ese riesgo se cubre fijando la versión.
- **LiveKit Agents, TEN, FastRTC y Vocode**, descartados en la investigación de transporte (#6).
