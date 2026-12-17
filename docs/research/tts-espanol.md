# Investigación: TTS en streaming para español

Ticket: #4 · Mapa: #1 · Fecha: 2026-12-17

## Pregunta

¿Qué TTS locales generan español natural (sin acento extranjero) con salida en streaming y baja latencia al primer audio, en AMD (ROCm/Vulkan) o en CPU? ¿Cuáles ofrecen voces genéricas de calidad y cuáles clonación a partir de un audio de referencia? Compara con el qwentts.cpp actual. Indica la VRAM y la licencia.

## Contexto y restricciones

- Hardware: Ryzen 7 7700X, RX 9060 XT 16 GB (gfx1200, RDNA4), Arch Linux. El LLM ocupa hasta ~10 GB de VRAM, así que el TTS dispone de **~4–6 GB como máximo**, compartidos con el STT si este corre en el backend.
- Hoy: `QwenTtsAdaptador` llama a [qwentts.cpp](https://github.com/ServeurpersoCom/qwentts.cpp) (`tts-server`) con latentes `.spk/.rvq` de la voz de Aigis (inglés) y pide `response_format: "wav"`, es decir, espera el audio completo antes de reproducir.
- Se quieren varios adaptadores para el puerto TTS.

## Conclusión corta

1. **El acento británico no lo causa el motor, sino la referencia.** Qwen3-TTS clona timbre *y* acento del audio de referencia; ninguna de sus voces predefinidas es nativa en español ([README de Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)). Si se clona una voz grabada por una persona hablante nativa de español de España, el problema debería desaparecer. Además, el adaptador actual no aprovecha el streaming que qwentts.cpp ya ofrece (`response_format: "pcm"`).
2. **Recomendación principal:** seguir con **Qwen3-TTS 12 Hz vía qwentts.cpp (Vulkan)**, cambiando a una voz de referencia en español de España, forzando `language: "es"` y consumiendo PCM en streaming. Es el cambio más barato, Apache-2.0/MIT y el mejor dato publicado en español (WER 1,13 % y similitud de hablante 0,814 con el 1.7B).
3. **Alternativas para otros adaptadores:** Chatterbox Multilingual **es-es** (MIT, ajuste fino específico de España; sin streaming y sin mantenimiento), **Pocket TTS** (CPU, streaming, ~200 ms al primer audio, CC-BY-4.0) y, solo para uso personal (licencia no comercial), **VoXtream3** (20 ms al primer paquete, entrada de texto en streaming) o **Phonon-40M-es** (voz es-ES, apta para navegador).
4. **Falta validar de oído.** Ninguna fuente primaria mide el *acento* (España frente a Latinoamérica o acento extranjero); las métricas publicadas son WER y similitud. Hace falta una prueba de escucha corta en el hardware real antes de cerrar el ADR.

## Comparativa

Leyenda: TTFA = tiempo hasta el primer audio. "Declarado" = cifra del autor, no medida en este hardware.

| Candidato | Español | Variante de España | Streaming / TTFA | Voces genéricas | Clonación | Tamaño / VRAM | AMD / CPU | Licencia |
|---|---|---|---|---|---|---|---|---|
| **Qwen3-TTS 12 Hz** (0.6B / 1.7B) vía **qwentts.cpp** (actual) | Sí, 1 de 10 idiomas | No hay voz predefinida en español; depende de la referencia | Sí; 97 ms (0.6B) / 101 ms (1.7B) declarados en GPU con vLLM. qwentts.cpp emite PCM s16le en streaming | 9 voces predefinidas (CustomVoice), ninguna hispanohablante; VoiceDesign (1.7B) crea voces a partir de una descripción | Sí (Base), 3 s de referencia | 0.6B / 1.7B; Q8_0 y Q4_K_M. VRAM no publicada | Vulkan (AMD/Intel) y CPU en qwentts.cpp; el paquete Python oficial solo muestra CUDA | Apache-2.0 (modelo), MIT (qwentts.cpp) |
| **Chatterbox Multilingual V3** + pack **es-es** | Sí, 1 de 23 idiomas | **Sí**: `ResembleAI/Chatterbox-Multilingual-es-es`, "optimized for Spanish as spoken in Spain" | No documentado | Voz por defecto sin referencia | Sí (`audio_prompt_path`) | 0,5B; checkpoint T3 de 2,14 GB en fp32 | PyTorch (cuda/cpu/mps); AMD no mencionado (ROCm vía PyTorch sin verificar) | MIT; marca de agua PerTh en todo el audio; **proyecto retirado (agosto 2026)** |
| **Pocket TTS** (Kyutai) | Sí, 1 de 7 idiomas | Voz `lola` (acento no documentado) | Sí; ~200 ms al primer fragmento en CPU (2 núcleos) | Voces predefinidas con licencia propia | Sí (WAV, se puede exportar el embedding) | ~100M | **CPU** por diseño; GPU no oficial; hay ports a ONNX y WASM | CC-BY-4.0 (pesos), modelo con acceso condicionado en HF |
| **VoXtream3** (KTH) | Sí, 80 idiomas | Voces de prompt masculina y femenina por idioma | **Full-stream**: acepta texto palabra a palabra; 20 ms al primer paquete (RTX 3090) | Par de voces por idioma | Sí, 3–15 s | 0,5B; ~3 GB VRAM (+2 GB con mejora del prompt) | Probado con CUDA; CPU en tiempo real con GGUF q8_0 vía llama.cpp; ROCm no mencionado | Código MIT; **pesos CC-BY-NC-4.0** |
| **Phonon-40M-es** (Gradium) | Solo español | **Sí**: benchmarks "Spanish (Spain)", voz destacada Iker (es-es) | Sí, por fragmentos | ~100 voces en `gradium/phonon-voices` | Solo en su estudio web | 40M | CPU, navegador (`phonon-tts`), Rust, C/C++ | Runtime MIT/Apache-2.0; **pesos y voces CC-BY-NC-4.0** |
| **Fun-CosyVoice3** 0.5B | Sí, 1 de 9 idiomas | Depende de la referencia | Bi-streaming, ~150 ms declarados | No documentadas para v3 | Sí, cross-lingual | 0,5B | PyTorch; AMD no mencionado | Apache-2.0 (repositorio) |
| **Supertonic 3** | Sí, 1 de 31 idiomas | Acento no documentado | No mencionado | 10 estilos predefinidos (M1–M5, F1–F5) | No en pesos abiertos | ~99M, ONNX | CPU, WebGPU/WASM en navegador | Código MIT, modelo OpenRAIL-M; **repositorio archivado** |
| **Piper** (es_ES) | Sí | **Sí**: voces `carlfm`, `davefx`, `mls_10246`, `mls_9972`, `sharvard` | No mencionado en piper1-gpl | Sí | No | Muy pequeño (VITS) | CPU | GPL-3.0; buscan mantenedores |
| **Kokoro-82M** | Sí (`ef_dora`, `em_alex`, `em_santa`) | No documentado | Por frases | 3 voces, sin nota de calidad | No | 82M | CPU / ONNX | Apache-2.0 |

### Descartados

- **Voxtral 4B TTS** (Mistral): necesita una GPU de ≥16 GB, no cabe junto al LLM; pesos CC-BY-NC-4.0 ([model card](https://huggingface.co/mistralai/Voxtral-4B-TTS-2603)).
- **Fish Audio S2 Pro**: pesos con licencia de investigación no comercial, modelo grande y TTFA de ~100 ms medido en H200; no confirma el español como idioma de primer nivel ([HF](https://huggingface.co/fishaudio/s2-pro)).
- **NVIDIA Magpie TTS Multilingual 357M**: incluye español, pero sus voces predefinidas son inglesas, se eliminó la clonación y el stack oficial (NeMo/Riva/TensorRT) es NVIDIA ([model card](https://huggingface.co/nvidia/magpie_tts_multilingual_357m)).
- **Kokoro-82M**: el propio autor advierte que el soporte de idiomas distintos del inglés "may be absent or thin" ([VOICES.md](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md)). Solo sirve como último recurso.

## Detalle por candidato

### Qwen3-TTS vía qwentts.cpp (actual): recomendado

- Español en la tabla multilingüe del informe técnico (Tabla 6), modelos Base clonando ([arXiv 2601.15621](https://arxiv.org/html/2601.15621)):

  | Modelo | WER ↓ | SIM ↑ |
  |---|---|---|
  | 12Hz-0.6B-Base | 1,491 | 0,812 |
  | 12Hz-1.7B-Base | 1,126 | 0,814 |
  | MiniMax | 1,029 | 0,762 |
  | ElevenLabs | 1,084 | 0,615 |

  Es decir, la inteligibilidad está al nivel de los comerciales y la clonación es la más fiel. Eso explica el síntoma: copia muy bien la voz de referencia, incluido su acento inglés.
- Latencia al primer paquete (Tabla 2, concurrencia 1): 97 ms (0.6B) y 101 ms (1.7B), medida con vLLM, torch.compile y CUDA Graph. No es extrapolable directamente a qwentts.cpp con Vulkan; hay que medirla.
- Voces predefinidas (CustomVoice): Vivian, Serena, Uncle_Fu, Dylan, Eric (chino), Ryan, Aiden (inglés), Ono_Anna (japonés), Sohee (coreano). El README recomienda usar cada voz en su idioma nativo, así que **ninguna es buena opción "genérica" para español** ([README](https://github.com/QwenLM/Qwen3-TTS)). La vía genérica es clonar una voz española (Base) o diseñarla con VoiceDesign (solo 1.7B).
- qwentts.cpp ([repo](https://github.com/ServeurpersoCom/qwentts.cpp)): MIT; backends CUDA, Vulkan ("AMD/Intel GPU") y CPU (ROCm aparece en la descripción, pero no tiene script de compilación); `tts-server` con `POST /v1/audio/voices` (WAV o latentes) y `POST /v1/audio/speech` con `language` y `response_format` `"pcm"` (streaming s16le) o `"wav"`. Admite Base, CustomVoice y VoiceDesign. No publica VRAM ni latencias.
- El paquete Python oficial `qwen-tts` no muestra ejemplos de streaming por fragmentos, y vLLM-Omni todavía solo ofrece inferencia offline según el README. **Para streaming en local, qwentts.cpp es hoy el camino más directo.**
- Cambios concretos para el adaptador:
  1. Registrar una voz de referencia **nativa de español de España** con permiso de uso: una grabación propia o de alguien que consienta, o un clip de un corpus con licencia permisiva. Hay que regenerar `.spk/.rvq` o enviar el WAV.
  2. Enviar `language: "es"` en cada petición.
  3. Usar `response_format: "pcm"` y reproducir los fragmentos a medida que llegan, en lugar de esperar al WAV completo.
  4. Probar 0.6B frente a 1.7B en Q8_0: el 1.7B tiene mejor WER en español y habilita VoiceDesign.

### Chatterbox Multilingual es-es: alternativa GPU con acento de España garantizado

- Es el único modelo permisivo (MIT) con un ajuste fino declarado para **español de España** ([es-es](https://huggingface.co/ResembleAI/Chatterbox-Multilingual-es-es); tabla de packs en el [README](https://raw.githubusercontent.com/resemble-ai/chatterbox/master/README.md)). También existe `es-mx-latam`.
- Genera con voz por defecto sin referencia, o clona con `audio_prompt_path`.
- Pegas: el proyecto está **retirado y sin mantenimiento desde agosto de 2026**; no documenta streaming (habría que trocear por frases); el audio lleva siempre la marca de agua PerTh; los ejemplos usan `cuda`/`cpu`/`mps` y AMD no aparece (debería funcionar con PyTorch ROCm, sin verificar). El checkpoint fp32 pesa 2,14 GB.

### Pocket TTS: alternativa CPU (libera VRAM)

- ~100M parámetros, streaming, ~200 ms al primer fragmento en CPU con 2 núcleos (cifra de un MacBook Air M4), ~6× tiempo real ([README](https://raw.githubusercontent.com/kyutai-labs/pocket-tts/main/README.md)).
- Español oficial, con una voz predefinida en español (`lola`) y clonación a partir de un WAV. El acento de `lola` no está documentado.
- Pesos CC-BY-4.0 con acceso condicionado en Hugging Face; cada voz tiene su propia licencia ([HF](https://huggingface.co/kyutai/pocket-tts)). `serve` y Docker solo funcionan en CPU.
- Encaja bien si el LLM aprieta la VRAM, y existen ports a WASM y ONNX si algún día se quiere síntesis en el cliente.

### VoXtream3: la menor latencia, solo para uso personal

- Diciembre de 2026, 0,5B, 80 idiomas, **streaming de entrada y salida**: acepta el texto palabra a palabra (encaja con el streaming de tokens del LLM), 20 ms al primer paquete y RTF 0,091 en una RTX 3090, ~3 GB de VRAM ([repo](https://github.com/herimor/voxtream), [HF](https://huggingface.co/herimor/voxtream3), [arXiv 2612.07804](https://arxiv.org/abs/2612.07804)).
- CPU en tiempo real con GGUF q8_0 vía llama.cpp. Solo se ha probado con CUDA; con ROCm habría que verificarlo.
- **Pesos CC-BY-NC-4.0**: válidos para un asistente personal, pero no si Eclipse se distribuye o se usa comercialmente.

### Phonon-40M-es: español de España ligero (no comercial)

- Modelo de 40M solo para español, con benchmarks etiquetados "Spanish (Spain)" y voz destacada es-es; streaming; runtimes Python, navegador, Rust y C/C++, y servidor compatible con OpenAI ([HF](https://huggingface.co/gradium/phonon-40m-es)).
- Pesos y voces CC-BY-NC-4.0. La clonación solo está disponible en su estudio web.

### Otros

- **Fun-CosyVoice3 0.5B**: español, bi-streaming de ~150 ms, Apache-2.0, solo clonación ([repo](https://github.com/FunAudioLLM/CosyVoice)). Técnicamente viable, pero cubre el mismo hueco que Qwen3-TTS con peores datos publicados.
- **Supertonic 3**: 31 idiomas, ~99M, ONNX y navegador, pero el repositorio está archivado y la clonación no está en los pesos abiertos ([repo](https://github.com/supertone-inc/supertonic)).
- **Piper**: cinco voces es_ES, CPU y muy rápido, pero GPL-3.0 y en busca de mantenedores ([voces](https://huggingface.co/rhasspy/piper-voices/tree/main/es/es_ES), [repo](https://github.com/OHF-Voice/piper1-gpl)). Sirve como red de seguridad.

## Soporte AMD (gfx1200)

- AMD lista la RX 9060 XT (gfx1200) como soportada en PyTorch sobre ROCm 7.x en Linux; la página de 7.12 todavía es *preview* ([ROCm 7.12 PyTorch](https://rocm.docs.amd.com/en/7.12.0-preview/rocm-for-ai/pytorch.html), [release notes 7.11](https://rocm.docs.amd.com/en/7.11.0-preview/about/release-notes.html)). Los modelos en PyTorch (Chatterbox, CosyVoice, VoXtream3, Pocket) deberían funcionar, pero ninguno documenta AMD.
- El camino con menos fricción en esta GPU es **GGML con Vulkan** (qwentts.cpp; también llama.cpp para VoXtream3 en GGUF), lo que evita los problemas conocidos de rocBLAS/gfx1200 que menciona el mapa.
- La alternativa sin GPU es la CPU (Pocket TTS, Piper, Supertonic, Phonon).

## Presupuesto de VRAM

Con ~10 GB para el LLM quedan ~6 GB. Qwen3-TTS 0.6B o 1.7B en Q8_0 y VoXtream3 (~3 GB declarados) caben. Chatterbox en fp32 probablemente también, aunque no hay cifra publicada. Voxtral (≥16 GB) no cabe. Las cifras de VRAM de qwentts.cpp no están publicadas y hay que medirlas.

## Recomendación para el puerto TTS

| Prioridad | Adaptador | Por qué |
|---|---|---|
| 1 (por defecto) | `QwenTtsAdaptador` (qwentts.cpp, Vulkan) con voz de referencia es-ES y PCM en streaming | Ya está integrado; es Apache/MIT; tiene los mejores datos en español; soporta streaming; corre en Vulkan |
| 2 | Pocket TTS (CPU) | Libera VRAM, hace streaming y es CC-BY |
| 3 | Chatterbox es-es (GPU, PyTorch ROCm) | Acento de España garantizado por el ajuste fino, con licencia MIT; sin streaming y sin mantenimiento |
| Experimental (no comercial) | VoXtream3 | Latencia mínima y entrada de texto en streaming |
| Red de seguridad | Piper es_ES | CPU y robusto |

## Preguntas abiertas y pasos siguientes

- **Prueba de escucha** (encaja con un ticket de prototipo o benchmark): la misma frase en Qwen3-TTS (referencia es-ES, 0.6B y 1.7B), Chatterbox es-es, Pocket `lola` y Piper `davefx`, midiendo TTFA y VRAM reales en la RX 9060 XT.
- **Origen de la voz de referencia**: grabación propia o de alguien con consentimiento, o un corpus con licencia permisiva. Esto conecta con la decisión de la nueva "Persona" y su voz genérica.
- La VRAM de qwentts.cpp por cuantización y la latencia con Vulkan no están publicadas, así que hay que medirlas.
- Si Eclipse se distribuirá algún día, hay que descartar los pesos NC (VoXtream3, Phonon, Voxtral y Fish).
