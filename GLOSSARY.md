# Glosario

**Eclipse**
Nombre definitivo del producto: el asistente de voz local en su conjunto. Sustituyó a **Aigis** en el rebranding (#48): es el `nombre_producto`, el paquete y el CLI (`eclipse`).
_Evitar_: usarlo como nombre de la personalidad del asistente.

**Aigis**
Nombre de trabajo provisional del producto hasta el rebranding a **Eclipse** (#48). Solo lo conservan el repo (`davd-snchz/Aigis`), su carpeta y los documentos históricos; la **Persona** ya se presenta como Eclipse. No es el personaje de ficción del prototipo.

**Persona**
Personalidad y voz del asistente: system prompt + voz de referencia que clona el TTS. Independiente del nombre del producto. No tiene nombre propio: se presenta con el nombre del producto.
_Evitar_: personaje, avatar.

**Modo push-to-talk**
Modo de escucha por defecto: el usuario mantiene pulsado un control mientras habla; soltarlo marca el fin del turno, sin detector de turnos.

**Modo manos libres**
Modo de escucha alternativo (toggle): el micro está siempre abierto y el VAD + detector de turnos deciden cuándo habla el usuario y cuándo ha terminado.
_Evitar_: VAD abierto (el VAD es una pieza, no el modo).

**Turno**
Una intervención completa de un hablante (usuario o asistente).

**Latencia de respuesta**
Tiempo desde que el usuario termina de hablar (suelta el control o deja de hablar) hasta que oye el primer audio del asistente. Se mide desde el oído del usuario, no desde lo que marca el servidor.

**Interrupción**
Cuando el usuario toma la palabra mientras el asistente piensa o habla; el asistente se calla y descarta lo que no llegó a decir. En push-to-talk la dispara pulsar el control; en manos libres, la voz detectada.
_Evitar_: barge-in (en prosa en español).

**Interrupción falsa**
En manos libres, un ruido, una tos o un eco que parecía una **Interrupción** pero no contenía palabras. Mientras se decide, el asistente baja la voz sin callarse; si resulta falsa, recupera el volumen y sigue.

**Bucle de voz**
El ciclo que convierte lo que dice el usuario en la respuesta hablada del asistente: escuchar, transcribir, pensar y hablar, con la **Interrupción** incluida. La **Delegación** queda fuera: el Bucle de voz la lanza, pero no la contiene.
_Evitar_: pipeline, orquestador (en prosa).

**Delegación**
Cuando el LLM del asistente encarga una tarea a un **Agente delegado**. Siempre es asíncrona: el asistente acusa el encargo, la conversación sigue y el resultado se anuncia más tarde, en **Reposo**.

**Agente delegado**
Agente externo, más capaz que el asistente, que recibe un encargo y devuelve un resultado sin preguntar nada a mitad de camino. Puede ser local o de la nube.
_Evitar_: subagente, worker.

**Dispositivo activo**
El único dispositivo desde el que se habla con el asistente en un momento dado. Hay una sola conversación: al conectarse otro dispositivo, este pasa a ser el Dispositivo activo y el anterior se desconecta. La conversación y las **Delegaciones** en curso siguen en el nuevo.
_Evitar_: sesión, cliente (en prosa).

**Reposo**
Momento en que nadie tiene la palabra: el asistente no está hablando, el usuario no habla y no hay ningún control de push-to-talk pulsado. Solo en Reposo el asistente toma la palabra por iniciativa propia, por ejemplo para anunciar el resultado de una **Delegación**.
_Evitar_: confundirlo con **Dormido**.

**Dormido**
Estado del asistente sin modelos cargados: no puede escuchar ni hablar, pero sigue llevando las **Delegaciones** en curso. Se duerme al pasar un tiempo sin **Dispositivo activo** o cuando el usuario lo pide.
_Evitar_: confundirlo con **Reposo**, apagado.

**Despertar**
Pasar de **Dormido** a poder conversar. Mientras despierta, el asistente no acepta voz.
