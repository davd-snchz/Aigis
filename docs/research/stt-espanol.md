# Investigación: STT en streaming para español

> Ticket: #3 (mapa #1). Fecha: 2026-12-17.
> Hardware de referencia: Ryzen 7 7700X, AMD RX 9060 XT 16 GB (gfx1200, RDNA4), Arch Linux, ROCm y Vulkan.
> Clientes: navegador de escritorio y móvil.

## Pregunta

¿Qué modelos y runtimes de STT dan la mejor latencia y precisión en español, tanto en el **cliente** (navegador WASM/WebGPU/ONNX, móvil) como en el **servidor** (CPU 7700X o GPU AMD)? ¿Soportan streaming o transcripción parcial? Comparación con el Whisper large-v3-turbo actual (`WhisperOnnxAdaptador`, ONNX en `CPUExecutionProvider`).

## Resumen (TL;DR)

1. **En precisión, Whisper large-v3-turbo sigue estando arriba en español** (FLEURS-es 2,55 % WER). Cambiar de modelo compensa por **velocidad y streaming**, no por precisión, salvo que se use Cohere Transcribe 2.0.
2. **Recomendación para el servidor, modo push-to-talk (el primero que se implementa):** **Parakeet TDT 0.6B v3** (CC-BY-4.0, FLEURS-es 3,43–3,45 %) con **parakeet.cpp sobre Vulkan**. Es el que mejor equilibra precisión, velocidad y madurez en GPU AMD. Como alternativa con mejor WER está **Cohere Transcribe 2.0 Nano** (Apache-2.0, 450M, FLEURS-es 2,68 %) con transcribe.cpp/Vulkan, pero salió hace diez días y el runtime está poco probado.
3. **Recomendación para el servidor, modo VAD abierto (streaming con parciales):** **Nemotron 3.5 ASR Streaming 0.6B** (OpenMDW-1.1, FLEURS-es 4,26 % con chunks de 560 ms), también con parakeet.cpp. Es un streaming de verdad, con caché y chunks de 80 ms a 1,12 s. **Voxtral Realtime 4B** es más preciso (3,31 % a 480 ms), pero depende de vLLM sobre ROCm/RDNA4 y ocupa unos 16 GB de VRAM: inviable al lado del LLM y del TTS.
4. **Cliente (navegador):** el STT en el cliente debe ser **opcional, nunca el camino por defecto**. En escritorio con WebGPU es viable con **parakeet.js** (Parakeet v3 en ONNX Runtime Web, unos 0,5–0,6 GB de descarga). En móvil, la opción realista es la **Web Speech API en modo local** (`processLocally`), que cuesta cero bytes pero solo existe en Chrome/Edge y no se controla el modelo. Por eso **el STT por defecto debería ir en el servidor**, que tiene la GPU.
5. **Whisper large-v3-turbo** se queda como adaptador de referencia (baseline), pero pasando de ONNX/CPU a **whisper.cpp con Vulkan o HIP** (gfx120x documentado).

## Matriz de candidatos

WER en % sobre **FLEURS español** salvo que se indique otra cosa. Las cifras de fuentes distintas usan normalizaciones distintas, así que tómalas como orientativas. La tabla de Cohere es la única que compara varios modelos bajo las mismas condiciones.

| Modelo | Params | Licencia | WER es (FLEURS) | Streaming nativo | Runtimes relevantes (AMD / web) | Fuente |
|---|---|---|---|---|---|---|
| **Whisper large-v3-turbo** (actual) | 809M | MIT | 2,55 | No (ventana deslizante "naive" en whisper-stream) | whisper.cpp (Vulkan, HIP, WASM), transformers.js | [Cohere 2.0 card][cohere2], [whisper.cpp][wcpp] |
| Whisper large-v3 | 1,55B | MIT | 2,53 | No | igual | [Cohere 2.0 card][cohere2] |
| **Parakeet TDT 0.6B v3** | 0,6B | CC-BY-4.0 | 3,45 (MLS-es 4,39; CoVoST-es 3,41) | Chunked/buffered (NeMo); no es cache-aware | parakeet.cpp (CPU, **Vulkan**, HIP sin probar), sherpa-onnx (int8, ~487 MB), onnx-asr, **parakeet.js (WebGPU/WASM)** | [card][parakeet], [parakeet.cpp][pcpp], [sherpa][sherpa-nemo], [parakeet.js][pjs] |
| **Nemotron 3.5 ASR Streaming 0.6B** | 0,6B | OpenMDW-1.1 (uso comercial permitido) | 4,87 @80 ms · 4,64 @160 · 4,39 @320 · **4,26 @560** · 4,11 @1,12 s | **Sí, cache-aware** | NeMo, NeMo-Speech.cpp (GGUF), parakeet.cpp (CPU/Vulkan), HF Transformers ≥5.13 | [card][nemo35], [parakeet.cpp][pcpp] |
| Nemotron-Labs Unified ASR 0.6B | 0,6B | OpenMDW-1.1 | 3,61 offline · 4,53 @1,12 s · 4,94 @0,56 s · 5,38 @0,32 s · 7,15 @0,16 s | Sí (buffered, latencia configurable) | NeMo, parakeet.cpp | [card][unified] |
| **Voxtral Mini 4B Realtime 2602** | 4,4B | Apache-2.0 | 4,59 @240 ms · **3,31 @480** · 2,98 @960 · 2,71 @2,4 s (MCV-es 6,05 @480) | **Sí** (retardo configurable, múltiplos de 80 ms) | vLLM (Realtime API, WebSocket), Transformers ≥5.2; ports en C/Rust/MLX; **no hay llama.cpp**; necesita una GPU de ≥16 GB | [paper][voxtral-paper], [card][voxtral-card] |
| Qwen3-ASR 1.7B / 0.6B | 1,7B / 0,6B | Apache-2.0 | 1.7B: 3,36 (CV-es 4,65; MLS-es 4,63) · 0.6B: 4,94 | Sí, pero **solo con vLLM** (chunks de 2 s) | vLLM, Transformers, sherpa-onnx | [paper][qwen-paper], [README][qwen-readme] |
| **Cohere Transcribe 2.0** | 2B | Apache-2.0 | **2,06** | No (vLLM ofrece "streaming" segmentado por VAD) | Transformers, vLLM, transcribe.cpp (Vulkan), ONNX Runtime Web (comunidad) | [card][cohere2] |
| **Cohere Transcribe 2.0 Nano** | 450M | Apache-2.0 | **2,68** | No (igual que el anterior) | transcribe.cpp (CPU/Vulkan), ONNX Runtime Web + WebGPU (comunidad), vLLM | [card][cohere2nano] |
| Moonshine (streaming) | tiny a medium | MIT (excepto modelos *legacy* no ingleses: licencia no comercial) | no publicado para es | Sí | Python, JS/WASM, iOS, Android | [repo][moonshine] |
| Kyutai STT | 1B / 2.6B | — | **No soporta español** (solo en/fr) | Sí | — | [kyutai][kyutai] |
| Voxtral Mini Transcribe Realtime 3 | — | **Pesos no abiertos** (solo API) | — | Sí | — | [docs Mistral][voxtral3] |
| Web Speech API on-device | — | Navegador | no publicado | Sí (resultados intermedios) | Chrome ≥139, Edge (es-ES documentado en Edge 150); no está en Firefox | [MDN][mdn], [Edge][edge] |

## Hallazgos

### 1. Whisper large-v3-turbo: buena precisión, mala forma para streaming

- En FLEURS-es está prácticamente a la par de large-v3 (2,55 frente a 2,53) y supera a Parakeet v3 y a Qwen3-ASR-1.7B ([tabla de Cohere 2.0][cohere2]).
- No tiene streaming nativo. `whisper-stream` de whisper.cpp vuelve a transcribir la ventana cada 0,5 s, y el propio proyecto lo llama un ejemplo *"naive"* ([whisper.cpp][wcpp]). Para tener parciales hay que reprocesar, lo que cuesta cómputo y produce texto inestable.
- La implementación actual (ONNX en CPU) está desaprovechando la GPU. whisper.cpp documenta la compilación con `-DGGML_HIP=1 -DAMDGPU_TARGETS="gfx1201"` (para la 9060 XT habría que usar `gfx1200`) y con `-DGGML_VULKAN=1` ([whisper.cpp][wcpp]). También trae Silero-VAD integrado.
- Las alucinaciones ("gracias por ver", "suscríbete"...), que hoy se filtran a mano en `WhisperOnnxAdaptador`, son un problema conocido de Whisper. Los modelos transducer (Parakeet/Nemotron) no generan texto libre de esa manera. **Esto es una inferencia**: no he encontrado una fuente primaria que lo cuantifique en español.

### 2. Familia NVIDIA (Parakeet / Nemotron): la mejor opción práctica en AMD

- **Parakeet TDT 0.6B v3**: 25 idiomas europeos con detección automática. Las cifras en español son FLEURS 3,45, MLS 4,39 y CoVoST 3,41, con decodificación greedy y sin LM ([card][parakeet]). Licencia CC-BY-4.0.
- **Nemotron 3.5 ASR Streaming 0.6B** (publicado el 04/06/2026): 40 *locales* y streaming *cache-aware* con chunks de 80 ms, 160 ms, 320 ms, 560 ms y 1,12 s. Se elige el idioma con `target_lang=es-ES` o `auto`. En FLEURS-es (una sola fila que junta es-ES y es-US) da 4,26 % con 560 ms y 4,11 % con 1,12 s ([card][nemo35]). La licencia es OpenMDW-1.1, que permite uso comercial.
- **parakeet.cpp** (MIT, sobre ggml) soporta Parakeet TDT v3, Nemotron 3.5 Streaming (offline y streaming) y Nemotron Unified. Tiene **binarios Vulkan para Linux** y una API C de streaming. Según su README, HIP/ROCm "se reenvía a ggml" pero no está probado. Los backends GPU no pasan por CI ([parakeet.cpp][pcpp]). Por tanto: **con Vulkan debería funcionar en la 9060 XT, pero hay que verificarlo.**
- NeMo oficial solo lista hardware NVIDIA, así que en AMD el camino es parakeet.cpp o ONNX (sherpa-onnx / onnx-asr). sherpa-onnx publica `sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8` ([docs sherpa-onnx][sherpa-nemo]), que corre bien en CPU, Android e iOS.

### 3. Voxtral Realtime: el mejor streaming abierto, pero no cabe en este hardware

- Con un retardo de 480 ms (el punto recomendado) da 3,31 % en FLEURS-es. Con 960 ms baja a 2,98 %, prácticamente al nivel de Whisper offline (2,81 en la misma tabla) ([paper][voxtral-paper]).
- Su model card pide **una GPU de ≥16 GB** y vLLM ([card][voxtral-card]). Con una 9060 XT de 16 GB compartida con el LLM y el TTS no es viable. Además vLLM sobre RDNA4 tiene asperezas conocidas: FP8 cae a FP32 y los kernels AITER hay que desactivarlos ([foro vLLM][vllm-rdna4]), aunque AMD ya publica wheels de vLLM para gfx1200 ([docs ROCm vLLM][rocm-vllm]).
- Mistral dio la versión 2602 por obsoleta en favor de "Voxtral Mini Transcribe Realtime 3", que **no tiene pesos abiertos** ([docs Mistral][voxtral3]). Es un riesgo de futuro.
- Conclusión: conviene vigilarlo, pero no adoptarlo ahora.

### 4. Qwen3-ASR: bueno en precisión, streaming atado a vLLM

- El 1.7B da 3,36 en FLEURS-es y el 0.6B, 4,94 ([paper][qwen-paper]). En streaming pierde unos 0,6–0,9 puntos de WER en inglés y chino (el paper no da cifras de español en streaming).
- El README dice textualmente: *"streaming inference is only available with the vLLM backend"* ([README][qwen-readme]). Eso arrastra los mismos problemas de ROCm que Voxtral. Sin streaming no ofrece nada que no dé Parakeet.

### 5. Cohere Transcribe 2.0 / Nano: el mejor WER abierto, sin streaming y muy reciente

- El 2.0 (2B) da 2,06 y el Nano (450M) 2,68 en FLEURS-es. Ambos son Apache-2.0, con 14 idiomas y detección de idioma ([card 2.0][cohere2], [card Nano][cohere2nano]).
- No tienen streaming nativo: vLLM solo ofrece "streaming" segmentado por VAD. **Encaja muy bien con push-to-talk**, porque ahí se transcribe la frase completa al soltar el botón.
- Hay runtime GGUF (transcribe.cpp, con CPU, Metal, Vulkan y CUDA) y ONNX Runtime Web con WebGPU (conversiones de la comunidad).
- El informe técnico es del 07/12/2026, así que el ecosistema es muy inmaduro. Es un buen candidato para un segundo adaptador de "alta precisión" cuando haya ports estables.

### 6. Cliente: navegador de escritorio y móvil

- **parakeet.js** (MIT, npm): Parakeet v3 sobre ONNX Runtime Web, con el encoder en WebGPU y el decoder en WASM. Trae helpers de streaming (`createStreamingTranscriber`, `pushAudioChunk`) y cachea en IndexedDB. Necesita COOP/COEP para WASM multihilo. No publica benchmarks ([parakeet.js][pjs]). Su streaming consiste en retranscribir un búfer que crece ([Space demo][pjs-space]).
- **Transformers.js v4** (WebGPU con fallback a WASM) tiene demos de Whisper, Cohere Transcribe y granite-speech en el navegador ([guía WebGPU][tjs]). Hay incluso una demo comunitaria de Voxtral Realtime con WebGPU, pero 4B parámetros no es razonable para un móvil.
- **whisper.cpp WASM** (`stream.wasm`) existe, pero solo en CPU y con modelos pequeños, que en español pierden mucha precisión.
- **Web Speech API on-device**: `SpeechRecognition.processLocally`, `available()` e `install()` están en Chrome desde la versión 139 y en Edge. Edge documenta es-ES para reconocimiento local; para Chrome no he encontrado una lista oficial de idiomas locales ([MDN][mdn], [Edge][edge], [hilo Chromium][chromium]). No está en Firefox, y en iOS/Safari no hay garantía de que funcione en local. Su ventaja es que no descarga nada y da resultados intermedios nativos.
- **Móvil**: una descarga de ~0,5 GB y WebGPU irregular hacen que un 0.6B en el navegador del móvil sea frágil. La alternativa móvil real es una app nativa con sherpa-onnx o Moonshine, que queda fuera de alcance por ahora.
- **Conclusión**: con la GPU de 16 GB en casa, **lo coherente es hacer el STT en el servidor y enviar audio Opus/PCM por WebSocket**. El STT en el cliente sería un adaptador opcional, útil para ahorrar ancho de banda o para privacidad en escritorio. Esto matiza la idea inicial (Q5) de ejecutar el STT en el frontend. Lo que sí conviene dejar en el cliente es el **VAD** (Silero en el navegador es pequeño), para no enviar silencio.

## Recomendación: adaptadores propuestos

| Prioridad | Adaptador | Dónde | Modo | Por qué |
|---|---|---|---|---|
| 1 (por defecto) | `ParakeetCppAdaptador` (Parakeet TDT 0.6B v3, parakeet.cpp + Vulkan) | Servidor | Push-to-talk (offline por frase) | Rápido, maduro, 25 idiomas, CC-BY-4.0. Usa la GPU AMD sin depender de ROCm |
| 2 | `NemotronStreamingAdaptador` (Nemotron 3.5 ASR Streaming, parakeet.cpp) | Servidor | VAD abierto / parciales | Streaming cache-aware real; el chunk de 560 ms es el equilibrio razonable |
| 3 | `WhisperCppAdaptador` (large-v3-turbo, whisper.cpp Vulkan/HIP) | Servidor | Push-to-talk | Baseline de precisión, sustituye a ONNX/CPU |
| 4 (a vigilar) | `CohereTranscribeAdaptador` (2.0 Nano, transcribe.cpp) | Servidor | Push-to-talk | Mejor WER abierto en es por tamaño; esperar a que maduren los runtimes |
| Opcional cliente | `WebSpeechAdaptador` (on-device) / `ParakeetJsAdaptador` (WebGPU) | Navegador | Ambos | Sin servidor para STT en escritorio con Chrome/Edge |
| Descartados | Voxtral Realtime (VRAM y vLLM/ROCm), Qwen3-ASR streaming (solo vLLM), Kyutai (sin español), Voxtral Realtime 3 (cerrado) | — | — | — |

Este diseño encaja con una interfaz de puerto `Transcriptor` con dos capacidades: `transcribir(audio) -> texto` (frase completa) y, opcionalmente, `stream(chunks) -> parciales/finales`. Solo los adaptadores de streaming implementarían la segunda.

## Preguntas abiertas / siguiente paso

- **Validar en el hardware real**: que parakeet.cpp con Vulkan funcione en la gfx1200, la latencia por frase de 2–5 s y la VRAM ocupada junto al LLM y el TTS. Ninguna fuente da cifras para RDNA4. Propongo un ticket de benchmark con unas 50 frases propias en español: WER y latencia de Whisper-turbo (whisper.cpp) frente a Parakeet v3 frente a Nemotron 3.5 frente a Cohere Nano.
- Confirmar si Chrome (no solo Edge) ofrece es-ES en `processLocally` con `SpeechRecognition.available({langs:["es-ES"], processLocally:true})`.
- Moonshine para español: no he encontrado ni cifras de WER ni una confirmación clara de la licencia del modelo en español.
- Las cifras de WER salen de fuentes con normalizaciones distintas, y FLEURS es habla leída, no conversacional. Por eso el benchmark propio manda.

## Fuentes

[cohere2]: https://huggingface.co/CohereLabs/cohere-transcribe-2.0
[cohere2nano]: https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano
[wcpp]: https://github.com/ggml-org/whisper.cpp
[parakeet]: https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3
[pcpp]: https://github.com/mudler/parakeet.cpp
[sherpa-nemo]: https://k2-fsa.github.io/sherpa/onnx/nemo/index.html
[pjs]: https://github.com/ysdede/parakeet.js
[pjs-space]: https://huggingface.co/spaces/RobinsAIWorld/parakeet-v3-streaming
[nemo35]: https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b
[unified]: https://huggingface.co/nvidia/nemotron-labs-unified-asr-0.6b
[voxtral-paper]: https://arxiv.org/abs/2602.11298
[voxtral-card]: https://huggingface.co/mistralai/Voxtral-Mini-4B-Realtime-2602
[voxtral3]: https://docs.mistral.ai/models/voxtral-mini-transcribe-realtime-3-0
[qwen-paper]: https://arxiv.org/abs/2601.21337
[qwen-readme]: https://github.com/QwenLM/Qwen3-ASR
[moonshine]: https://github.com/moonshine-ai/moonshine
[kyutai]: https://huggingface.co/kyutai/stt-1b-en_fr
[mdn]: https://developer.mozilla.org/docs/Web/API/SpeechRecognition/processLocally
[edge]: https://learn.microsoft.com/en-us/microsoft-edge/web-platform/speech-recognition-api
[chromium]: https://groups.google.com/a/chromium.org/g/chrome-ai-dev-preview-discuss/c/Rlyc2uAsFCY
[tjs]: https://huggingface.co/docs/transformers.js/guides/webgpu
[vllm-rdna4]: https://discuss.vllm.ai/t/native-fp8-wmma-support-for-amd-rdna4-rx-9070-xt-r9700-in-vllm/1900
[rocm-vllm]: https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/inference/vllm.html

- Cohere Transcribe 2.0, model card (tabla comparativa FLEURS-es): <https://huggingface.co/CohereLabs/cohere-transcribe-2.0>
- Cohere Transcribe 2.0 Nano, model card: <https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano>
- whisper.cpp README: <https://github.com/ggml-org/whisper.cpp>
- Parakeet TDT 0.6B v3, model card: <https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3>
- parakeet.cpp README: <https://github.com/mudler/parakeet.cpp>
- sherpa-onnx, modelos NeMo: <https://k2-fsa.github.io/sherpa/onnx/nemo/index.html>
- parakeet.js: <https://github.com/ysdede/parakeet.js>
- Nemotron 3.5 ASR Streaming 0.6B, model card: <https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b>
- Nemotron-Labs Unified ASR 0.6B, model card: <https://huggingface.co/nvidia/nemotron-labs-unified-asr-0.6b>
- Voxtral Realtime, paper (arXiv 2602.11298): <https://arxiv.org/abs/2602.11298>
- Voxtral Mini 4B Realtime 2602, model card: <https://huggingface.co/mistralai/Voxtral-Mini-4B-Realtime-2602>
- Voxtral Mini Transcribe Realtime 3 (docs de Mistral): <https://docs.mistral.ai/models/voxtral-mini-transcribe-realtime-3-0>
- Qwen3-ASR, informe técnico (arXiv 2601.21337): <https://arxiv.org/abs/2601.21337>
- Qwen3-ASR README: <https://github.com/QwenLM/Qwen3-ASR>
- Moonshine: <https://github.com/moonshine-ai/moonshine>
- Kyutai STT: <https://huggingface.co/kyutai/stt-1b-en_fr>
- MDN `processLocally`: <https://developer.mozilla.org/docs/Web/API/SpeechRecognition/processLocally>
- Microsoft Edge, Speech Recognition API: <https://learn.microsoft.com/en-us/microsoft-edge/web-platform/speech-recognition-api>
- Hilo de Chromium sobre Web Speech on-device: <https://groups.google.com/a/chromium.org/g/chrome-ai-dev-preview-discuss/c/Rlyc2uAsFCY>
- Transformers.js, guía WebGPU: <https://huggingface.co/docs/transformers.js/guides/webgpu>
- Foro vLLM, RDNA4 FP8: <https://discuss.vllm.ai/t/native-fp8-wmma-support-for-amd-rdna4-rx-9070-xt-r9700-in-vllm/1900>
- AMD ROCm, vLLM: <https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/inference/vllm.html>
