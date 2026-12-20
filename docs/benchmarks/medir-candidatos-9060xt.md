# Medidas de los candidatos en la RX 9060 XT

> Ticket: [Medir los candidatos en la RX 9060 XT](https://github.com/davd-snchz/Aigis/issues/18) (mapa [#1](https://github.com/davd-snchz/Aigis/issues/1)). Fecha: 2026-12-20.
> Máquina: Ryzen 7 7700X, 30 GB de RAM, RX 9060 XT 16 GB (gfx1200), Arch Linux, Mesa RADV 26.3.1, ROCm 10.1.
> El escritorio ocupa unos 1,2 GB de VRAM, que **no** se cuentan en las cifras de abajo.
> Scripts en `docs/benchmarks/scripts/`.

## Respuesta corta

- **LLM: Gemma 4 12B QAT Q4_0 sobre Vulkan.** Fue el único que acertó **9/9** en tool calling en español, en las 4 repeticiones. Ocupa **8,3 GB** con 8k de contexto (por debajo del límite de 10 GB) y genera a 40 t/s. Los modelos pequeños fallan justo en lo que importa a Aigis: no delegar y responder "voy a delegarlo" sin llamar a la tool.
- **Vulkan gana a ROCm** en los cuatro modelos, tanto en prefill como en generación. Se confirma el backend por defecto de la investigación.
- **STT: Parakeet TDT 0.6B v3 (parakeet.cpp, Vulkan)** funciona en la gfx1200. Con Common Voice es-ES da **2,2 % de WER y 58 ms** por frase, frente a 4,7 % y 166 ms de Whisper turbo. Con la voz del usuario (30 frases, micro Bluetooth) da **11,9 % y 47 ms**, frente a 14,7 % y 152 ms de Whisper. En ambos casos falla sobre todo en términos en inglés y nombres propios (Claude, commits, Aigis, pipecat). En CPU, Parakeet sigue siendo viable (120–165 ms) y Whisper no (4,1 s).
- **TTS: Qwen3-TTS 0.6B (qwentts.cpp, Vulkan)** clonando una voz de España, con `--lang spanish` y PCM en streaming: **~65 ms hasta el primer audio** y unas 6,6× tiempo real. En la escucha a ciegas el acento sonó nativo y el 0.6B se valoró **igual que el 1.7B**. La referencia pesa más que el tamaño del modelo. Las voces predefinidas de Pocket TTS suenan **latinoamericanas**: descartadas.
- **VRAM total** (Gemma 12B + Parakeet + Qwen3-TTS, cargados a la vez y con carga simultánea): **pico de 12,0 GB con el TTS 0.6B** (13,0 GB con el 1.7B). Sumando el escritorio quedan unos 2,8 GB libres de 16.

## LLM

Builds: llama.cpp `ece963f41` (10450), una con `-DGGML_VULKAN=ON` y otra con `-DGGML_HIP=ON -DGPU_TARGETS=gfx1200`. Siempre con `-dev Vulkan0|ROCm0`, porque sin ese flag llama.cpp **reparte capas con la iGPU** del 7700X.

### `llama-bench` (`-ngl 99 -fa 1 -p 512 -n 128 -r 3`)

| Modelo (GGUF) | Vulkan pp512 | Vulkan tg128 | ROCm pp512 | ROCm tg128 |
|---|---:|---:|---:|---:|
| Gemma 4 12B it QAT Q4_0 (google) | 1703 | **40,0** | 1501 | 38,0 |
| Qwen3.5-9B Q4_K_M (unsloth) | 1844 | 53,5 | 1791 | 48,8 |
| Ministral 3 8B Instruct 2512 Q4_K_M (unsloth) | 2202 | 57,2 | 2020 | 54,3 |
| Qwen3.5-4B Q4_K_M (unsloth) | 2597 | 88,6 | 2551 | 70,1 |

En t/s. El GGUF oficial de Mistral (`mistralai/…-GGUF`) **no carga** en este llama.cpp (`invalid gguf type for tokenizer.ggml.scores`); el de unsloth sí.

### `llama-server` con 8k de contexto y tool calling en español

Flags: `-c 8192 -fa on --jinja --reasoning off --reasoning-budget 0 --reasoning-format deepseek`, y en cada petición `chat_template_kwargs: {enable_thinking: false}`. La prueba (`tools_test.py`) usa tres tools (`delegar_tarea`, `consultar_delegaciones`, `cancelar_delegacion`) y 9 casos: 4 que deben delegar, 3 de charla, 1 consulta de estado y 1 multiturno que debe cancelar la delegación `d-7` usando el id devuelto. Temperatura 0,2, con 4 repeticiones (salieron idénticas).

| Modelo | VRAM (8k) | Aciertos | Fallos | Fugas de CoT | TTFT respuesta directa |
|---|---:|---:|---|---:|---:|
| **Gemma 4 12B QAT** | **8,35 GB** | **9/9** | — | 0 | 0,17 s |
| Qwen3.5-4B | 3,15 GB | 8/9 | no consulta el estado | 0 | 0,06 s |
| Ministral 3 8B | 5,87 GB | 7/9 | correo y tests: dice "voy a delegar" sin llamar a la tool | 0 | 0,04 s |
| Qwen3.5-9B | 5,43 GB | 6/9 | issues, correo y estado: lo anuncia sin llamar a la tool | 0 | 0,08 s |

- Ningún modelo filtró el pensamiento a `content` con las tres capas de la investigación.
- El fallo típico es **anunciar la delegación en texto sin llamar a la tool**, algo que el usuario oiría como si se hubiera hecho. La investigación esperaba que Qwen3.5-9B fuera el mejor en tool calling por benchmarks, y aquí quedó el último.
- El TTFT con la tool es de 0,3–0,5 s en Gemma, sin prompt cache en caliente.

## STT

Builds: whisper.cpp (master, Vulkan) con `ggml-large-v3-turbo.bin` (f16) y parakeet.cpp (master, `-DPARAKEET_GGML_VULKAN=ON`) con `tdt-0.6b-v3-q8_0.gguf`. Los dos se miden como servidor HTTP con el modelo ya cargado: una petición por frase, en caliente, con 8 hilos en CPU. WER normalizado (minúsculas y sin puntuación).

### Common Voice 17 es, 40 frases con acento de España (validation, 0 votos negativos)

| Motor | Dispositivo | WER | Latencia media | p90 |
|---|---|---:|---:|---:|
| **Parakeet v3** | GPU (Vulkan) | **2,21 %** | **0,058 s** | 0,069 s |
| Parakeet v3 | CPU | 2,70 % | 0,165 s | 0,213 s |
| Whisper turbo | GPU (Vulkan) | 4,67 % | 0,166 s | 0,177 s |
| Whisper turbo | CPU | 5,16 % | 4,187 s | 4,231 s |

Las frases duran 5,7 s de media. Los errores de Parakeet son nombres propios (Heechul, Tony Ahn), compuestos ("minitorneo" → "mini torneo") y un "Ya que lugar" → "Y aquel lugar".

### Frases propias (30, voz y micro del usuario)

Las frases son órdenes y preguntas típicas de asistente (`scripts/frases.txt`), grabadas con el auricular Bluetooth (micro por defecto) a 16 kHz con `grabar.sh`. Duran 4,1 s de media.

| Motor | Dispositivo | WER | WER sin contar números en cifra* | Latencia media | p90 |
|---|---|---:|---:|---:|---:|
| **Parakeet v3** | GPU (Vulkan) | **11,9 %** | **11,9 %** | **0,047 s** | 0,061 s |
| Parakeet v3 | CPU | 11,6 % | 11,6 % | 0,122 s | 0,169 s |
| Whisper turbo | GPU (Vulkan) | 14,7 % | ~12,6 % | 0,152 s | 0,165 s |
| Whisper turbo | CPU | 14,3 % | ~12,3 % | 4,131 s | 4,199 s |

\* Whisper escribe "10", "8" y "2026" en cifras y la referencia los tiene en letra. Quitando esos ~6 errores, los dos motores quedan casi a la par en precisión, pero Parakeet es 3 veces más rápido en GPU y el único viable en CPU.

- Con la voz y el micro reales, el WER sube a ~12 % (frente a 2,2 % en Common Voice). Los errores se concentran en **términos propios y en inglés**: Claude → "Cloud", commits → "cómics", Aigis → "IS"/"IGS", pipecat → "PyPCAD", ROCm → "rock m", transformer → "transicional"/"trastorno". El resto son tildes (estas/dejalo) y algunas palabras sueltas ("cuarto de hora" → "cuarto de la", "Cancela" → "Será").
- Hay errores que cambian el sentido de una orden, como "Cancela la búsqueda" → "Será la búsqueda". Merece la pena que el LLM confirme las acciones destructivas o las reformule en el acuse.
- El micro Bluetooth (perfil manos libres) puede inflar estas cifras. Queda pendiente repetir la prueba con un micro de escritorio.
- Los dos motores escriben "para" cinco veces en la frase 5: la grabación lo repite más que la referencia.

## TTS

### Velocidad y VRAM

qwentts.cpp `a8a7716` (Vulkan), servidor `tts-server --lang spanish`, voz registrada por WAV y texto de referencia, `response_format: pcm`, 5 frases de asistente × 2 voces. Talker 1.7B convertido con `convert.py` y cuantizado a Q8_0; codec `qwen-tokenizer-12hz-Q8_0`.

| Motor | Dispositivo | VRAM cargado / pico | TTFA medio (máx.) | RTF |
|---|---|---:|---:|---:|
| Qwen3-TTS 0.6B Base Q8_0 | GPU (Vulkan) | 2,05 / 2,64 GB | 0,064 s (0,141) | 0,151 |
| Qwen3-TTS 1.7B Base Q8_0 | GPU (Vulkan) | 3,08 / 3,68 GB | 0,076 s (0,154) | 0,195 |
| Pocket TTS 4.0.1 (`spanish`) | CPU, 4 hilos | 0 | 0,049 s (0,058) | 0,168 |

Pocket necesita `tokenizers<1`: con 1.0.0 falla (`get_vocab_size`). Las voces predefinidas vienen de `kyutai/pocket-tts-without-voice-cloning` y no piden login; clonar sí lo pediría.

### Escucha a ciegas

Las referencias son dos clips CC0 de Common Voice 17 es: una mujer de Centro-Sur peninsular (8,7 s) y un hombre de Norte peninsular (8,1 s). Se oyeron seis muestras con las letras barajadas, cada una con las mismas cinco frases.

| Muestra | Naturalidad (1–5) | ¿Acento de España? |
|---|---:|---|
| Qwen3-TTS 1.7B, clon hombre | 4 | sí |
| Qwen3-TTS 0.6B, clon hombre | 4 | sí |
| Qwen3-TTS 1.7B, clon mujer | 3 | sí |
| Qwen3-TTS 0.6B, clon mujer | 3 | sí |
| Pocket `rafael` | 3 | no, suena latinoamericano |
| Pocket `lola` | 2 | no, suena latinoamericano |

- Clonar una voz nativa **arregla el acento**, como predecía la investigación.
- El 0.6B y el 1.7B quedan empatados en cada voz. Lo que cambió la nota fue **la referencia**: elegir bien la voz (lo decide La nueva Persona) importa más que el tamaño.
- Pocket solo con sus voces predefinidas no sirve para es-ES. Clonar con Pocket queda sin probar.

## VRAM total

`vram_total.sh` carga a la vez llama-server (Gemma 4 12B QAT, 8k), parakeet-server (Vulkan) y tts-server, y lanza 3 rondas simultáneas de STT, LLM y TTS (con una voz clonada real).

| Combinación | Cargado | Pico | + escritorio |
|---|---:|---:|---:|
| Gemma 12B + Parakeet v3 + Qwen3-TTS **0.6B** | 11,69 GB | **12,00 GB** | ~13,2 GB de 16 |
| Gemma 12B + Parakeet v3 + Qwen3-TTS 1.7B | 12,71 GB | 13,02 GB | ~14,2 GB de 16 |

Smart Turn (CPU) y Silero no ocupan VRAM. Con Pocket en CPU en lugar de Qwen3-TTS, el total bajaría a unos 9,6 GB.

## Cómo reproducirlo

Los modelos van en `~/models`. Las builds están en `~/llama.cpp/build` (Vulkan), `~/llama.cpp/build-hip`, `~/bench/whisper.cpp` y `~/bench/parakeet.cpp`. Los scripts suponen esas rutas.
