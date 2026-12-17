# Investigación: LLM local para el bucle de voz

> Ticket: [#2](https://github.com/davd-snchz/Aigis/issues/2) (mapa [#1](https://github.com/davd-snchz/Aigis/issues/1)). Fecha: 2026-12-17.
> Hardware objetivo: Ryzen 7 7700X, 30 GB de RAM (`free -g`), AMD RX 9060 XT 16 GB (`gfx1200`, RDNA4), Arch Linux con ROCm y Vulkan.
> Presupuesto: **≤ 10 GB de VRAM para el LLM**. STT y TTS comparten la GPU.
> Las cifras de VRAM y velocidad marcadas como *estimación* se han calculado a partir de los tamaños de archivo y las configs publicadas. No se han medido en esta máquina.

## Respuesta corta

- **Runtime:** `llama-server` (llama.cpp) como **proceso aparte**, con su API compatible con OpenAI (`/v1/chat/completions`, streaming y `tools`). El backend por defecto sería **Vulkan** y el alternativo **ROCm/HIP**. El adaptador del LLM pasa a ser un cliente OpenAI genérico. Así, cambiar de modelo es cuestión de configuración, y el adaptador deja de cargar llama.cpp dentro del proceso de Python (que es lo que hoy provoca el choque de rocBLAS con torch).
- **Modelo principal:** **Gemma 4 12B it, QAT Q4_0** (GGUF oficial de Google, 6,98 GB). Su español es bueno (MMMLU 83,4) y su uso de herramientas es decente (τ²-bench 69,0). Es Apache 2.0, llama.cpp tiene un parser dedicado para su formato y es la misma familia que ya se usa. *Estimación:* unos 8–8,7 GB de VRAM con 8k de contexto.
- **Alternativa con mejor tool calling:** **Qwen3.5-9B**, Q4_K_M (5,68 GB): τ²-bench 79,1 y BFCL-V4 66,1. Es Apache 2.0 y cubre 201 idiomas. Gasta menos VRAM (unos 6,5 GB, *estimación*) y genera más rápido. Hay que desactivar explícitamente el thinking, que viene activado por defecto.
- **Alternativa sin razonamiento:** **Ministral 3 8B Instruct 2512**, Q4_K_M (5,2 GB). Es un modelo instruct puro, sin cadena de pensamiento que filtrar. Cita el español de forma explícita y tiene function calling nativo (Apache 2.0). Es más antiguo (diciembre de 2025).
- **Respaldo ligero:** **Qwen3.5-4B**, Q4_K_M (2,74 GB), por si STT y TTS acaban ocupando más GPU de lo previsto.
- **Desactivar el CoT:** se hace en tres capas. (1) Plantilla: `enable_thinking: false` o no poner `<|think|>`. (2) Servidor: `--reasoning off` y `--reasoning-format deepseek`, que llevan cualquier pensamiento a `reasoning_content`. (3) Adaptador: solo se lee `delta.content` y, como red de seguridad, se eliminan los bloques `<|channel>…<channel|>` y `<think>…</think>`.

---

## 1. Runtimes

### 1.1 Comparativa

| Runtime | Soporte de `gfx1200` | API OpenAI + streaming + tools | Control del razonamiento | Encaje con Aigis |
|---|---|---|---|---|
| **llama.cpp `llama-server`** | HIP: se compila con `-DGGML_HIP=ON -DGPU_TARGETS=gfx1200` ([build.md](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)). Vulkan: `-DGGML_VULKAN=ON`. Hay además un backend experimental "HRX" que lista `gfx1200` y no necesita ROCm ([build.md#hrx](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)). | Sí. Hay parsers dedicados para Gemma 4 (`peg-gemma4`) y Ministral/Mistral 3, y un "autoparser" para plantillas tipo Qwen ([common/chat.cpp](https://github.com/ggml-org/llama.cpp/blob/master/common/chat.cpp)). Las tool calls paralelas se activan con `parallel_tool_calls` ([server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)). | `--reasoning on/off/auto`, `--reasoning-budget N` (0 = cortar en seco), `--reasoning-format none/deepseek`, `--chat-template-kwargs` global y `chat_template_kwargs` por petición ([server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)) | **Recomendado.** Usa GGUF y control fino de VRAM (`-ngl`, `-ctk/-ctv`, `--n-cpu-moe`). Trae prompt cache (`cache_prompt`, activado por defecto) y decodificación especulativa (`--spec-type draft-mtp`, `ngram-*`…). |
| **Ollama** | Lista la RX 9060 XT en ROCm (requiere el driver ROCm v7) y trae Vulkan "activado por defecto" ([docs.ollama.com/gpu](https://docs.ollama.com/gpu)) | Sí (API nativa y compatible con OpenAI) | `think: false` en la API nativa ([docs.ollama.com/capabilities/thinking](https://docs.ollama.com/capabilities/thinking)). La página no documenta el equivalente en el endpoint OpenAI. | Válido para prototipar (`ollama pull gemma4:12b-it-qat`, 7,2 GB, [library](https://ollama.com/library/gemma4/tags)). Controla peor la VRAM, los flags de razonamiento y la decodificación especulativa. |
| **vLLM** | Lista "RX 9000 series (gfx1200/1201)" con ROCm ≥ 6.3. Las ruedas ROCm exigen Python 3.14 y hay imagen `vllm/vllm-openai-rocm` ([docs vLLM](https://docs.vllm.ai/en/latest/getting_started/installation/gpu.html)). | Sí (`--enable-auto-tool-choice --tool-call-parser …`) | `chat_template_kwargs` | **No recomendado aquí.** Está pensado para throughput con muchos usuarios, preasigna una fracción fija de VRAM (`gpu_memory_utilization`) y la página no menciona GGUF. Sí existe un checkpoint QAT `google/gemma-4-12B-it-qat-w4a16-ct` para vLLM, por si algún día hiciera falta. |

### 1.2 ¿Vulkan o ROCm en la RX 9060 XT?

Datos públicos de `llama-bench` con Llama 2 7B Q4_0 en una RX 9060 XT (commits distintos, así que la comparación es orientativa):

| Backend | FA | pp512 (t/s) | tg128 (t/s) | Fuente |
|---|---|---|---|---|
| Vulkan | on | 3228 | 74,0 | [discusión #10879](https://github.com/ggml-org/llama.cpp/discussions/10879) |
| ROCm/HIP | off | 1420 | 67,6 | [discusión #15021](https://github.com/ggml-org/llama.cpp/discussions/15021) |

**Recomendación:** empezar con Vulkan, por tres motivos. Es igual de rápido o más en estas cifras. No depende de rocBLAS, que es justo lo que hoy rompe el arranque (ver `docs/estado-del-proyecto.md` §8.2–8.3). Y el servidor TTS ya usa Vulkan. Conviene dejar ROCm compilado como alternativa y medir los dos con `llama-bench` y el modelo elegido antes de fijar uno.

### 1.3 Velocidad esperada (*estimación*)

La generación está limitada por el ancho de banda de memoria. Con 74 t/s para un modelo de 3,56 GB, la tarjeta mueve en la práctica unos 260 GB/s, de donde salen estas cifras aproximadas:

| Modelo (GGUF) | Pesos | tg estimado | Tiempo de prefill (≈1,5k tokens de system prompt + historial, a 1,5–3k t/s) |
|---|---|---|---|
| Gemma 4 12B QAT Q4_0 | 6,98 GB | ~35 t/s | ~0,5–1 s en frío; casi 0 con el prompt cache |
| Qwen3.5-9B Q4_K_M | 5,68 GB | ~45 t/s | parecido |
| Ministral 3 8B Q4_K_M | 5,2 GB | ~50 t/s | parecido |
| Qwen3.5-4B Q4_K_M | 2,74 GB | ~90 t/s | menor |

Hablar en voz alta consume unos 3–5 tokens por segundo, así que cualquiera de los cuatro va sobrado. La latencia que se nota es la del **tiempo al primer token** y la de la primera frase completa. Para reducirla: mantener estable el prefijo (system prompt y herramientas) para aprovechar `cache_prompt` y desactivar siempre el thinking.

---

## 2. Candidatos

### 2.1 Tabla comparativa

| | **Gemma 4 12B it** | **Qwen3.5-9B** | **Ministral 3 8B Instruct 2512** | **Qwen3.5-4B** |
|---|---|---|---|---|
| Publicación | 2026 (QAT: junio de 2026) | febrero/marzo de 2026 | diciembre de 2025 | marzo de 2026 |
| Parámetros | 11,95B denso ([model card](https://gemma.ai/models/gemma-4/model-card/)) | 9B denso, híbrido Gated DeltaNet y atención ([HF](https://huggingface.co/Qwen/Qwen3.5-9B)) | 8,4B LM + encoder de visión ([HF](https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512)) | 4B |
| Licencia | Apache 2.0 | Apache 2.0 | Apache 2.0 | Apache 2.0 |
| Idiomas | 35+ "out of the box", preentrenado en 140+ | 201 | "dozens", el español citado explícitamente | 201 |
| Multilingüe (benchmark) | MMMLU 83,4 | MMMLU 81,2 · MMLU-ProX 76,3 | (solo tabla propia) | MMMLU 76,1 |
| Herramientas (benchmark) | τ²-bench 69,0 | τ²-bench 79,1 · BFCL-V4 66,1 | "best-in-class agentic", sin τ²/BFCL en la card | τ²-bench 79,9 · BFCL-V4 50,3 |
| Razonamiento | Configurable; desactivado si no se pone `<|think|>` | **Activado por defecto**; se apaga con `enable_thinking: false` (no admite `/think` ni `/nothink`) | Ninguno en la variante Instruct (existe una variante aparte, `-Reasoning-2512`) | Igual que el 9B |
| GGUF recomendado | `google/gemma-4-12B-it-qat-q4_0-gguf` (6,98 GB) | `unsloth/Qwen3.5-9B-GGUF` Q4_K_M (5,68 GB) / UD-Q4_K_XL (5,97 GB) | `mistralai/Ministral-3-8B-Instruct-2512-GGUF` Q4_K_M (5,2 GB) | `unsloth/Qwen3.5-4B-GGUF` Q4_K_M (2,74 GB) |
| VRAM total, 8k de contexto (*estimación*) | ~8–8,7 GB | ~6,5 GB | ~6–6,5 GB | ~3,5 GB |
| Parser en llama.cpp | dedicado `peg-gemma4` | autoparser | dedicado Ministral/Mistral 3 | autoparser |
| Muestreo recomendado | T=1,0, top_p 0,95, top_k 64 | sin thinking: T=0,7, top_p 0,8, top_k 20, presence_penalty 1,5 | T < 0,1 | igual que el 9B |
| Extra | Entrada de **audio nativa** en el 12B (ASR, máx. 30 s) y drafter MTP (`mtp-gemma-4-12B-it-Q4_0.gguf`, 0,25 GB) | Visión (mmproj de 0,92 GB, no hace falta cargarlo) | Visión | — |

Fuentes de las cifras: [model card de Gemma 4](https://gemma.ai/models/gemma-4/model-card/), [card de la QAT GGUF](https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf), [Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B) (la misma tabla incluye el 4B), [Ministral 3 8B](https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512). Los tamaños de archivo salen de la API de árbol de Hugging Face de cada repo GGUF.

> Advertencia sobre los benchmarks: cada fabricante publica los suyos y con su propia configuración (Qwen probablemente en modo thinking). No son comparables uno a uno, y **ninguno mide tool calling en español**. Por eso el adaptador tiene que permitir cambiar de modelo y hay que hacer una prueba propia (§5).

### 2.2 Cálculo de la VRAM (*estimación*)

- **Gemma 4 12B** ([config](https://huggingface.co/unsloth/gemma-4-12b-it/raw/main/config.json)): 48 capas, de las que 40 son de ventana deslizante (1024 tokens, 8 cabezas KV × 256) y 8 globales (1 cabeza KV × 512). Con caché f16 y 8k de contexto salen unos 0,13 GB para las capas globales y unos 0,35–0,5 GB para las de ventana. Si se suman unos 0,5–1 GB de buffers de cómputo y los 6,98 GB de pesos, el total queda en **8–8,7 GB**. Con `-ctk q8_0 -ctv q8_0` la KV se reduce a la mitad. Hoy se usa Q5_K_M (8,4 GB): con el contexto añadido roza los 10 GB, y por eso conviene pasar a QAT Q4_0, que según Google conserva una calidad "similar a bfloat16".
- **Qwen3.5-9B** ([config](https://huggingface.co/Qwen/Qwen3.5-9B/raw/main/config.json)): 32 capas, de las que solo 8 tienen atención completa (4 cabezas KV × 256). Las demás son lineales y tienen un estado de tamaño fijo. Con 8k de contexto la KV ocupa unos 0,13 GB, y el total queda en **~6,5 GB**.

### 2.3 Descartados (y por qué)

| Modelo | Motivo |
|---|---|
| Qwen4-35B-A3B (3 de diciembre de 2026) | Es el modelo abierto más reciente de Qwen, pero tiene 35B parámetros más 20B de "n-gram embedding" y 2B de MTP ([HF](https://huggingface.co/Qwen/Qwen4-35B-A3B)). El Q4_K_M ocupa unos 33 GB ([ggml-org GGUF](https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF)), más que la VRAM y la RAM disponibles juntas. Qwen anuncia que la serie abierta de Qwen4 "is now on its way": **hay que revisar si sale un Qwen4 de unos 9B**, porque sería el candidato natural para sustituir a Qwen3.5-9B. |
| Gemma 4 26B A4B (MoE) | El Q4_0 ocupa 14,6 GB. Cabría con `--n-cpu-moe` (expertos en RAM), pero su τ²-bench (68,2) no mejora al 12B (69,0) y añade latencia por la CPU y presión sobre la RAM. |
| gpt-oss-20b | El MXFP4 ocupa 12,1 GB, por encima del presupuesto. Es de agosto de 2025 y no tiene ventaja clara en español. |
| Qwen3.8-27B, Qwen3.6-27B | Densos de 27B: en Q4 ocupan unos 16 GB y no caben. |
| Ministral 3 14B Instruct | El Q4_K_M ocupa 8,24 GB y, con la KV, roza los 10 GB. Es una opción si el 8B se queda corto, pero sin margen. |
| Gemma 4 E4B / E2B | τ²-bench de 42,2 y 24,5: demasiado flojos para usar herramientas MCP. |
| Granite Switch 4.1 8B (IBM) | Solo funciona en vLLM con un plugin; sus adapters están pensados para RAG y guardrails ([HF](https://huggingface.co/ibm-granite/granite-switch-4.1-8b)). |
| Salamandra/ALIA 7B fc (BSC) | Nativo en español y con function calling (Apache 2.0), pero el GGUF tiene **acceso restringido** y no he encontrado benchmarks comparables. Podría servir de curiosidad para un adaptador experimental. |

---

## 3. Desactivar o filtrar la cadena de pensamiento

### 3.1 Por modelo

- **Gemma 4:** el thinking se activa poniendo `<|think|>` al principio del system prompt y se desactiva quitándolo. **Aunque esté desactivado**, el 12B emite un bloque vacío `<|channel>thought\n<channel|>` antes de la respuesta. En conversaciones de varios turnos, el pensamiento anterior no debe volver a entrar en el historial, salvo en los turnos de tool call ([model card, §Thinking Mode](https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf)). Esto explica el riesgo descrito en `estado-del-proyecto.md` §3.3: hoy ese bloque puede acabar leído en voz alta.
- **Qwen3.5:** el thinking está **activado por defecto**. Se desactiva con `chat_template_kwargs: {"enable_thinking": false}`, y los switches `/think` y `/nothink` de Qwen3 ya no funcionan ([HF](https://huggingface.co/Qwen/Qwen3.5-9B)). La plantilla ya elimina el pensamiento del historial.
- **Ministral 3 Instruct:** no razona, así que no hay nada que filtrar. La variante `-Reasoning` es otro checkpoint.
- **Qwen4** (por si sale uno pequeño): `reasoning_effort` puede valer `off`, `low`, `high` o `xhigh`, y `enable_thinking=False` equivale a `off` ([HF](https://huggingface.co/Qwen/Qwen4-35B-A3B)).

### 3.2 En `llama-server` ([README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md))

- `--reasoning off`: le dice a la plantilla que no razone (por defecto vale `auto` y lo detecta de la plantilla).
- `--reasoning-budget 0`: si aun así el modelo abre un bloque de pensamiento, lo cierra de inmediato.
- `--reasoning-format deepseek`: lo que se piense va a `message.reasoning_content` (y a `delta.reasoning_content` en streaming), no a `content`. **No hay que usar** `none` ni `deepseek-legacy`, que dejan las etiquetas en `content`.
- No hay que lanzar el servidor con `-sp/--special`, que imprime los tokens especiales.
- Cada petición puede sobrescribir `chat_template_kwargs` (por ejemplo `{"enable_thinking": false}`).

### 3.3 En el adaptador (defensa en profundidad)

1. Leer solo `choices[0].delta.content` e ignorar `reasoning_content`.
2. Antes de mandar texto al TTS, eliminar con una máquina de estados en streaming lo que haya entre `<|channel>` y `<channel|>`, y entre `<think>` y `</think>`. Debe funcionar aunque la etiqueta llegue partida entre dos chunks.
3. Añadir `<` y `|` a `limpiar_texto()` para que ningún token especial que se escape llegue a sonar.

---

## 4. Configuración propuesta

```bash
# Gemma 4 12B QAT, Vulkan, todo en GPU, 8k de contexto, sin razonamiento
llama-server \
  -m ~/models/gemma-4-12b-it-qat-q4_0.gguf \
  -ngl all -c 8192 -fa on \
  --reasoning off --reasoning-budget 0 --reasoning-format deepseek \
  --host 127.0.0.1 --port 8082
```

- Para Qwen3.5-9B el comando es el mismo, cambiando el `.gguf` y añadiendo `--chat-template-kwargs '{"enable_thinking":false}'`.
- Opcional (**sin verificar** en esta GPU): decodificación especulativa MTP con `--spec-type draft-mtp` y el drafter de Gemma 4 (`ggml-org/gemma-4-12B-it-GGUF`, `mtp-…-Q4_0.gguf`, 0,25 GB). La card de la QAT advierte de que el drafter debe ser también QAT y de la misma precisión. Merece la pena medir si mejora el tiempo hasta la primera frase.
- El adaptador usa el SDK `openai` con `base_url` configurable, `stream=True`, `tools=[…]` (procedentes de MCP) y el muestreo del modelo en la configuración. Cambiar de modelo pasa a ser cambiar `.env` y el comando del servidor, no el código.

---

## 5. Pendiente de medir en esta máquina

1. VRAM real con STT y TTS cargados a la vez (`rocm-smi` o `amdgpu_top`) para cada candidato.
2. `llama-bench` con Vulkan frente a ROCm usando el GGUF elegido.
3. Una batería breve **en español** de 20–30 peticiones con herramientas MCP reales (si llama a la herramienta, si elige la correcta, si los argumentos son válidos y si responde en español sin pensar), pasada a Gemma 4 12B, Qwen3.5-9B y Ministral 3 8B con el mismo system prompt. Eso decide el modelo por defecto mejor que los benchmarks de los fabricantes.
4. Tiempo hasta la primera frase completa (que es lo que espera el TTS) con el prompt cache en caliente, y comprobar en particular que la caché de prefijo funciona bien con el modelo híbrido Qwen3.5 (`--ctx-checkpoints`).
5. Más adelante, y fuera de este ticket: la entrada de audio nativa de Gemma 4 12B podría ahorrar el STT en el servidor. Choca con la decisión de llevar el STT al frontend, pero conviene tenerlo presente.
