"""Umbrales de las reglas del dominio.

Son decisiones de la spec, no ajustes del usuario: viven aquí como constantes
con nombre y no en `config.toml`. Cambiar uno es un cambio de código, con su
commit y sus tests. También están aquí los márgenes de tiempo que cambian lo
que el usuario percibe (la Latencia de respuesta, el orden del historial).
"""

# Bucle de voz

UMBRAL_VAD = 0.7
"""Confianza mínima de Silero para considerar que hay voz (la de Pipecat por defecto)."""

GANANCIA_INTERRUPCION_FALSA = 0.2
"""Ganancia de reproducción del cliente mientras se decide si una Interrupción es falsa."""

PALABRAS_PARA_CONFIRMAR_INTERRUPCION = 1
"""Palabras transcritas que confirman una Interrupción en manos libres."""

VOZ_CONTINUA_PARA_CONFIRMAR_INTERRUPCION_S = 1.5
"""Segundos de voz continua que confirman una Interrupción aunque el STT no dé palabras."""

RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA = 512
"""Tokens del contexto del LLM que el recorte del historial deja libres para la respuesta.

Las respuestas habladas son cortas: 512 tokens son varios párrafos.
"""

RETRASO_FIN_DE_VOZ_S = 0.15
"""Cuánto se retrasa el fin del segmento de voz tras soltar.

El «soltar» llega por el data channel antes que el último audio por RTP (y, en
Pipecat, el audio cruza una cola que los frames de sistema se saltan): sin este
margen, el final de lo dicho se quedaría fuera del segmento que transcribe el STT.
Se suma a la Latencia de respuesta en push-to-talk.
"""

ESPERA_AL_TURNO_INTERRUMPIDO_S = 0.5
"""Lo más que se espera a que el Turno interrumpido del asistente quede en el historial.

Al confirmar una Interrupción por palabras en manos libres, el Turno del usuario
no se escribe hasta que el del asistente (con su marca «—») ya está escrito.
"""

CARACTERES_POR_TOKEN = 3
"""Estimación pesimista para contar tokens sin el tokenizador del modelo.

La habitual es 4 caracteres por token; con 3 el recorte se queda corto antes que pasarse.
"""

# Delegación

REPOSO_ANTES_DE_UN_AVISO_S = 1.0
"""Segundos de Reposo antes de anunciar un aviso de Delegación.

Deja sitio a la respuesta que está a punto de empezar y al usuario que va a contestar.
"""

CARACTERES_DEL_RESULTADO_PARA_EL_LLM = 2000
"""Caracteres del Resultado de una Delegación que lee el LLM (en el aviso y en `estado_tareas`).

Unos 700 tokens: de sobra para resumirlo de palabra, y el contexto sigue cabiendo
con varios Resultados largos. El texto completo llega a la app.
"""

# Supervisor de servidores de modelos

INACTIVIDAD_HASTA_DORMIR_S = 10 * 60
"""Segundos sin Dispositivo activo hasta pasar a Dormido."""

CAIDAS_HASTA_AVERIA = 3
"""Caídas de servidores de modelos dentro de la ventana que llevan a la avería."""

VENTANA_DE_CAIDAS_S = 2 * 60
"""Ventana, en segundos, en la que se cuentan las caídas."""

ESPERA_ANTES_DE_REINICIAR_S = 1
"""Backoff antes de relanzar un servidor caído; se dobla con cada caída dentro de la ventana."""

PLAZO_PARA_ESTAR_LISTO_S = 180
"""Segundos que tiene un servidor recién lanzado para pasar sus health checks.

Cargar el modelo más grande en la GPU tarda decenas de segundos; uno que no
termina en tres minutos está colgado: se mata y cuenta como caída.
"""

ESPERA_ENTRE_SIGTERM_Y_SIGKILL_S = 5
"""Segundos que tiene un servidor para terminar tras SIGTERM antes de recibir SIGKILL."""
