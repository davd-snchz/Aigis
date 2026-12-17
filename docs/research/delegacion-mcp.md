# Investigación: delegación asíncrona por MCP

> Ticket: [#8](https://github.com/davd-snchz/Aigis/issues/8) · Mapa: [#1](https://github.com/davd-snchz/Aigis/issues/1) · Desbloquea: [#14](https://github.com/davd-snchz/Aigis/issues/14)
> Fecha de la investigación: 2026-12-17. Fuentes primarias consultadas ese día (enlaces al final de cada sección).

## Pregunta

¿Cómo puede un LLM local pequeño (≤10 GB de VRAM, servido con un runtime tipo llama.cpp) actuar como cliente MCP y delegar tareas largas en agentes más capaces (Claude Agent SDK, Claude Code u otros servidores MCP) sin bloquear la conversación, y avisar por voz cuando terminan?

## Resumen (TL;DR)

1. **La especificación MCP vigente es la `2026-07-28`**, y cambió mucho respecto a la `2025-11-25`. Ahora no guarda estado (desaparecen `initialize` y las sesiones). Las *tasks* salen del núcleo y pasan a ser una **extensión oficial** (`io.modelcontextprotocol/tasks`), que funciona por sondeo (`tasks/get`) y con `tasks/update` y `tasks/cancel`. La elicitation y el sampling ya no son peticiones del servidor al cliente: el servidor devuelve un `input_required` y el cliente **reintenta la petición original** (patrón MRTR). Sampling, Roots y Logging quedan obsoletos (*deprecated*).
2. **El SDK oficial de Python (`mcp` v2.x, actual v2.3.0) implementa la 2026-07-28, pero todavía NO la extensión de tasks** (issue abierta [python-sdk#2806](https://github.com/modelcontextprotocol/python-sdk/issues/2806)). Según la matriz oficial, casi ningún cliente la soporta aún. Claude Code sí (v2.1.304+).
3. **`claude mcp serve` no sirve para delegar.** Expone las *herramientas* de Claude Code (Bash, Read, Edit…), no el agente. Para delegar una tarea completa en Claude, lo que encaja es el **Claude Agent SDK para Python** (`claude-agent-sdk`): `ClaudeSDKClient` con `interrupt()`, `max_turns`, `max_budget_usd` y permisos.
4. **No conviene que la asincronía dependa del protocolo.** Lo robusto es que el backend de Aigis tenga su propio **gestor de tareas en segundo plano** (asyncio). El LLM local llama a una herramienta `delegar_tarea` que responde al instante con «aceptada, id=…». Al terminar, el gestor mete un **evento** en la cola de la conversación y Aigis lo anuncia por voz cuando no está hablando ni escuchando.
5. **Tool calling en modelos pequeños: funciona en llamadas sueltas, falla en multi-turno.** En BFCL V4, Qwen3-8B (FC) saca un 80 % en llamadas «live» simples, pero solo un 42 % en multi-turno. Gemma-3-12b (que es lo que usa hoy Aigis) saca un 74 % y un 6 %. La recomendación: **muy pocas herramientas** (2–3), con esquemas planos, en modo nativo (`--jinja` en llama-server) y sin cuantizar el KV a q4.

---

## 1. Estado de la especificación MCP (2026-07-28)

La revisión vigente es la `2026-07-28` (`/specification/latest` redirige a ella). Los cambios que importan aquí ([Key Changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog)):

- **Sin estado**: se eliminan el handshake `initialize`/`notifications/initialized` y la cabecera `Mcp-Session-Id`. Cada petición lleva en `_meta` la versión del protocolo y las capacidades del cliente. Aparece `server/discover` para conocer versiones y capacidades (SEP-2575, SEP-2567).
- **Tasks como extensión**: «Move experimental tasks out of the core protocol and into an official extension (`io.modelcontextprotocol/tasks`)». Se sustituye el `tasks/result` bloqueante por sondeo con `tasks/get`, aparece `tasks/update` y desaparece `tasks/list`. Además, el servidor puede devolver una task sin que el cliente la pida en cada petición (SEP-2663).
- **Multi Round-Trip Requests (MRTR)**: se acaban las peticiones iniciadas por el servidor (`sampling/createMessage`, `elicitation/create`, `roots/list`). El servidor devuelve `resultType: "input_required"` con `inputRequests`, y el cliente reintenta la petición original adjuntando `inputResponses` (SEP-2322). Todos los resultados llevan ahora un `resultType` obligatorio.
- **Notificaciones**: `subscriptions/listen` sustituye al GET de HTTP y a `resources/subscribe`. Las notificaciones de una petición (`notifications/progress`) siguen viajando por el stream de respuesta de esa petición.
- **Se pierde la reanudación SSE**: si se rompe el stream de respuesta, la petición se pierde y hay que reemitirla. Para trabajos largos, esto es un argumento a favor de las tasks (o de un gestor propio) frente a mantener abierto un `tools/call`.
- **Obsoletos**: Roots, Sampling y Logging (SEP-2577). Migración sugerida para Sampling: «integrate directly with LLM provider APIs».

### 1.1 Extensión Tasks (`io.modelcontextprotocol/tasks`)

Fuente: [Tasks overview](https://modelcontextprotocol.io/extensions/tasks/overview) y [repo ext-tasks](https://github.com/modelcontextprotocol/ext-tasks). El esquema `2026-07-28` figura como *Stable*; el paquete TS va por v0.2.3 (pre-release).

- **Negociación**: el cliente declara `io.modelcontextprotocol/tasks` en las capacidades de cada petición y el servidor lo anuncia en `server/discover`. **Es el servidor quien decide** en cada petición si crea una task.
- **Flujo**: `tools/call` → `CreateTaskResult` (`resultType: "task"`, `taskId`, `status`, `ttlMs`, `pollIntervalMs`) → sondeo con `tasks/get` hasta llegar a un estado terminal → `result` o `error`.
- **Estados**: `working`, `input_required`, `completed`, `failed` y `cancelled`. Los tres últimos son terminales.
- **Entrada a mitad de la tarea**: en `input_required`, `tasks/get` incluye `inputRequests` (por ejemplo, una elicitation) y el cliente responde con `tasks/update`.
- **Cancelación**: `tasks/cancel` es **cooperativo**: «the server acknowledges the intent but is not obligated to stop the work».
- **Notificaciones push**: son opcionales, con `notifications/tasks` vía `subscriptions/listen`. «Polling is the default.»
- **Persistencia**: el cliente debe guardar los `taskId` para retomar el sondeo tras un reinicio.

### 1.2 Progreso y cancelación (núcleo)

- **Progreso** ([spec](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/progress)): el cliente pone un `progressToken` en `_meta` y el servidor *puede* enviar `notifications/progress` con `progress`, un `total` opcional y un `message` legible. Nada le obliga a enviarlas.
- **Cancelación** ([spec](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/cancellation)): en Streamable HTTP, cerrar el stream de respuesta *es* la cancelación. En stdio se envía `notifications/cancelled` con el `requestId`. La spec recomienda timeouts en todas las peticiones; se puede reiniciar el reloj al recibir progreso, pero siempre con un máximo.

### 1.3 Elicitation

Fuente: [spec](https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation).

- **Modo `form`**: esquemas JSON **planos** (sin anidar). Encaja bien con la voz: sí/no, elegir de una lista, un dato corto. Está prohibido usarlo para secretos (contraseñas, API keys, tokens o pagos).
- **Modo `url`**: el usuario abre una URL externa. Por voz no tiene sentido; habría que mandarlo a la futura web o UI.
- En 2026-07-28 llega mediante `input_required`, sea en un `tools/call` normal (MRTR) o dentro de una task (`tasks/update`).

## 2. Librerías cliente MCP en Python

| Opción | Estado (dic. 2026) | Notas |
| - | - | - |
| **`mcp` (SDK oficial) v2.x** | v2.3.0 (2026-10-02). Implementa 2026-07-28 y sirve a clientes de la era 2025 | API nueva: `async with Client(...)`, que acepta una URL (Streamable HTTP), un `StdioServerParameters` o un servidor en memoria. `ClientSession` sigue disponible como `client.session`. Admite `progress_callback`, y un timeout cancela el handler del servidor. MRTR: el cliente reintenta con las respuestas. **No implementa la extensión de tasks**: «The tasks extension (SEP-2663) … not implemented yet» ([v2.2.0](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.2.0); seguimiento en [#2806](https://github.com/modelcontextprotocol/python-sdk/issues/2806)). Se eliminó la API experimental de tasks de la v1. |
| `mcp` v1.x | Mantenimiento (v1.30.0) | Habla la 2025-11-25 y traía tasks experimentales (diseño antiguo, ya sustituido). No lo recomiendo para código nuevo. |
| FastMCP, mcp-use, fast-agent | — | En la [matriz de extensiones](https://modelcontextprotocol.io/extensions/client-matrix) ninguno marca soporte de Tasks. Solo Microsoft Agent Framework aparece como «Partial» (.NET). |

Fuentes: [What's new in v2](https://py.sdk.modelcontextprotocol.io/whats-new/), [README](https://github.com/modelcontextprotocol/python-sdk), [releases](https://github.com/modelcontextprotocol/python-sdk/releases).

**Implicación:** si un servidor MCP responde con una task, el cliente Python actual **no la entiende** (falla la validación del resultado, según se describe en [python-sdk#3226](https://github.com/modelcontextprotocol/python-sdk/issues/3226)). Hoy, la asincronía en Python hay que hacerla en nuestro lado: lanzar el `call_tool` en un `asyncio.Task` y no esperarlo desde el turno de conversación.

## 3. Delegar en Claude: Agent SDK frente a Claude Code como servidor MCP

### 3.1 `claude mcp serve` (Claude Code como servidor MCP)

Fuente: [Claude Code › MCP › Use Claude Code as an MCP server](https://code.claude.com/docs/en/mcp).

- «This MCP server only exposes Claude Code's tools to your MCP client, so your own client is responsible for implementing user confirmation for individual tool calls.»
- Por tanto, **no delega razonamiento**: quien decide qué herramientas usar sería nuestro LLM local, que es justo lo que queremos evitar. Sirve para darle manos al modelo local (leer ficheros, ejecutar comandos), no un cerebro mejor.
- Los comandos en segundo plano devuelven `backgroundOutputPath`, pero Claude Code «doesn't notify your client» al terminar. Habría que sondear el fichero.

### 3.2 Claude Agent SDK (Python)

Fuentes: [overview](https://code.claude.com/docs/en/agent-sdk/overview), [referencia Python](https://code.claude.com/docs/en/agent-sdk/python). Paquete `claude-agent-sdk`, v0.2.199 (2026-12-17).

- Es «Claude Code as a library»: el mismo bucle de agente, herramientas, subagentes, MCP, permisos, hooks y sesiones.
- `query()` sirve para tareas de un solo disparo. `ClaudeSDKClient` mantiene la sesión y admite **`interrupt()`** (cancelación real), `stop_task(task_id)` y streaming de mensajes. Los mensajes intermedios llegan como iterador asíncrono y valen como progreso.
- `ClaudeAgentOptions` incluye `max_turns`, **`max_budget_usd`**, `permission_mode`, `allowed_tools`/`disallowed_tools`, `can_use_tool` (callback de permisos), `cwd` y `mcp_servers`. Con esto se acota coste y riesgo.
- Corre como subproceso del binario de Claude Code, encaja de forma natural en un backend asyncio y **no necesita que nuestro cliente MCP soporte tasks**.
- **Autenticación**: la doc dice: «Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK. Use the API key authentication methods». Para Aigis hay que contar con una **API key** (coste por uso), sobre todo si algún día se distribuye.
- **Alternativa sin Python**: `claude -p --output-format json` como subproceso ([headless](https://code.claude.com/docs/en/headless)). Es menos control, pero cero dependencias.

### 3.3 Referencia: cómo lo resuelve Claude Code como cliente

Fuente: [Claude Code › MCP](https://code.claude.com/docs/en/mcp), secciones «Automatic backgrounding» y «MCP tasks».

Es un patrón de UX útil como referencia:

- Una llamada MCP que pasa de **2 minutos** se mueve sola a segundo plano. El agente sigue conversando y «gets the result when the call ends».
- Si el servidor soporta tasks (2026-07-28, v2.1.304+), la llamada vuelve en cuanto el servidor acepta el trabajo. Claude Code sondea el estado, muestra `statusMessage`, permite parar u obtener el resultado y contesta las preguntas (`input_required`) de la task.
- Timeouts por defecto: inactividad de 30 min en stdio y 5 min en HTTP; tope total de unas 28 h (`MCP_TOOL_TIMEOUT`).

Aigis debería imitar esa experiencia: **aceptar → seguir hablando → anunciar al terminar**.

## 4. Exponer herramientas MCP a un LLM local por tool calling

- **llama.cpp** ([docs/function-calling.md](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md)): `llama-server --jinja` ofrece el endpoint OpenAI `/v1/chat/completions` con `tools`. Hay formatos nativos (Qwen 2.5/Hermes, Llama 3.x, Mistral Nemo, GPT-OSS, Granite…) y un formato «Generic» para el resto, que «may consume more tokens and be less efficient». Las llamadas paralelas vienen desactivadas por defecto. Advertencia literal: «Beware of extreme KV quantizations (e.g. `-ctk q4_0`), they can substantially degrade the model's tool calling performance.»
- **Estado actual de Aigis**: `GemmaAdaptador` usa `llama_cpp.Llama` (llama-cpp-python) con `chat_format="gemma"`, sin herramientas. Para tool calling hace falta una plantilla que las soporte, o pasar a `llama-server --jinja` con un cliente OpenAI.
- **Puente MCP → tools OpenAI**: un `inputSchema` de MCP es JSON Schema, que es lo que espera `tools[].function.parameters`. Ojo: la 2026-07-28 permite cualquier keyword de JSON Schema 2020-12 y `$ref` (SEP-2106), y los modelos pequeños se atascan con esquemas complejos. **Recomendación: no exponer el catálogo MCP entero al modelo local.** Exponer 2–3 herramientas propias de Aigis, con esquemas planos, y que sea el backend quien hable MCP.

### 4.1 Fiabilidad del tool calling en modelos pequeños

Fuente: [BFCL V4](https://gorilla.cs.berkeley.edu/leaderboard.html), última actualización 2026-04-12. Datos extraídos de `data_overall.csv`. Ojo: los modelos posteriores a abril de 2026 no aparecen.

| Modelo (modo) | Global | Live (llamadas reales) | Multi-turno | Detección de irrelevancia |
| - | - | - | - | - |
| Claude-Opus-4-5 (FC), referencia | 77,5 % | — | — | — |
| Qwen3-8B (FC) | 42,6 % | 80,5 % | 41,8 % | 79,1 % |
| Qwen3-14B (FC) | 41,0 % | 80,0 % | 34,8 % | 81,9 % |
| xLAM-2-8b-fc-r (FC) | 46,7 % | 68,0 % | 70,0 % | 63,3 % |
| Qwen3-4B-Instruct-2507 (FC) | 35,7 % | 76,4 % | 22,1 % | 84,9 % |
| Mistral-small-2506 (FC) | 37,2 % | 77,3 % | 11,5 % | 87,9 % |
| Gemma-3-12b-it (Prompt) | 30,4 % | 74,2 % | 5,8 % | 70,3 % |
| Llama-3.1-8B-Instruct (Prompt) | 25,8 % | 70,8 % | 11,1 % | 42,7 % |

Lectura para Aigis:

- Elegir **una** herramienta de entre pocas a partir de una orden clara (columna «Live») funciona en torno al 75–80 % con modelos de 4–14B. Es aceptable si hay confirmación por voz.
- Encadenar herramientas en varios turnos falla mucho: **la orquestación compleja debe hacerla el agente delegado**, no el LLM local.
- «Irrelevance detection» mide no llamar a una herramienta cuando no toca. Un 70–85 % implica falsos disparos. Mitigaciones: que la delegación confirme («¿Quieres que se lo encargue a Claude?») o que haya una frase disparadora explícita («delega…», «encárgale…»).
- Los modelos en modo **FC nativo** rinden mejor que en modo «Prompt». Esto refuerza usar plantillas nativas (`--jinja`).
- Hay que medirlo con **frases propias en español**. BFCL es en inglés y no incluye la latencia de voz.

## 5. Patrones para avisar del final de la tarea en la conversación

Ninguna fuente primaria lo estandariza para la voz. Esto es diseño propio, apoyado en lo anterior:

1. **Responder al instante y seguir.** La herramienta `delegar_tarea` crea un trabajo en el gestor y devuelve en menos de 100 ms `{"id": "t3", "estado": "aceptada"}`. El LLM local dice «Me pongo con ello, te aviso al terminar».
2. **Gestor de tareas propio** (asyncio): una lista de trabajos con estado `working | input_required | completed | failed | cancelled`, que reutiliza a propósito el vocabulario de la extensión Tasks. Un trabajo puede ser:
   - una sesión del **Agent SDK** (`ClaudeSDKClient`), o
   - un `call_tool` a un servidor MCP lanzado en un `asyncio.Task`, con `progress_callback` y timeout, o
   - en el futuro, una **task MCP** sondeada con `tasks/get`, cuando el SDK de Python la soporte.
3. **Bandeja de eventos.** Al cambiar de estado, el gestor publica un evento («terminada», «falló», «necesita respuesta»). El orquestador de diálogo lo saca de la bandeja **solo cuando el sistema está en reposo**: no está hablando el TTS, no hay usuario hablando y no hay un PTT pulsado. Entonces inyecta un mensaje de sistema («La tarea t3 ha terminado; resultado: …») y pide al LLM local un **resumen hablado de 1–2 frases**. El resultado completo va a la UI o a un fichero, no a la voz.
4. **Progreso con moderación.** No narrar cada `notifications/progress`. Como mucho un aviso si la tarea supera N minutos, o contestar cuando el usuario pregunte («¿Cómo va lo de antes?» → herramienta `estado_tareas`).
5. **Preguntas a mitad de la tarea** (`input_required` o el `can_use_tool` del Agent SDK): se anuncian por voz en reposo y se espera la respuesta del usuario. Con push-to-talk, la siguiente pulsación responde a la pregunta pendiente. Solo sirven preguntas `form` simples; las `url` se mandan a la UI.
6. **Cancelación por voz**: «cancela lo de antes» → herramienta `cancelar_tarea(id)` → `ClaudeSDKClient.interrupt()`, cierre del stream o `tasks/cancel`. Siempre es cooperativa, así que hay que avisar si aun así terminó.
7. **Persistencia**: guardar en disco los trabajos con su id, para poder anunciarlos o recuperarlos tras reiniciar Aigis (lo mismo que pide la spec de Tasks para los `taskId`).

## 6. Recomendación

**Desacoplar la asincronía del protocolo.** El LLM local nunca habla MCP directamente: solo ve unas pocas herramientas de Aigis (`delegar_tarea`, `estado_tareas`, `cancelar_tarea`). El backend Python implementa un **gestor de tareas en segundo plano** y una **bandeja de eventos** que el orquestador de diálogo anuncia por voz cuando está en reposo.

Delegados, por orden:

1. **Claude Agent SDK (Python)** como delegado principal para tareas largas e «inteligentes». Da cancelación real (`interrupt`), límites de coste y turnos, y permisos. No depende de que el ecosistema soporte tasks. Requiere API key.
2. **Servidores MCP concretos** (herramientas rápidas o especializadas) mediante `mcp` v2 `Client`, cada llamada en su propio `asyncio.Task` con `progress_callback` y timeout.
3. **Extensión MCP Tasks**: diseñar la interfaz del gestor con sus mismos estados, para añadirla sin rediseño cuando el SDK de Python la implemente (#2806). No hay que bloquear el trabajo esperándola.

**Descartado**: `claude mcp serve` como delegado (expone herramientas, no el agente) y el sampling MCP (obsoleto).

**Pendiente de otros tickets**:

- **Elección del modelo local**: debe puntuarse también por tool calling nativo en español. Gemma 3 en modo prompt sale floja en BFCL; Qwen3-8B o 4B en modo FC son referencias razonables dentro de ≤10 GB de VRAM. Ojo con cuantizar el KV a q4.
- **#14 (síncrona o asíncrona)**: este informe apoya la opción preferida, decir «me pongo con ello», seguir conversando y avisar al terminar.
