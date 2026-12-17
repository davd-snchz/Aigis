# Aigis — Estado del proyecto

> Documento técnico del estado **actual del working tree**, a fecha 2026-12-17.
> Va dirigido a un desarrollador que no conoce el proyecto y tiene que entenderlo, arrancarlo y arreglarlo.
> Las rutas `archivo:línea` se refieren al working tree, salvo que se indique otra cosa. Lo que no se ha podido comprobar está marcado como **sin verificar**.

**Resumen rápido**

- Aigis es un asistente de voz local, en español, con la personalidad de la androide Aigis. La cadena es: micrófono → Silero VAD → Whisper (ONNX, CPU) → Namo (detector de turno, ONNX, CPU) → Gemma 4 12B (llama.cpp, mitad CPU y mitad GPU ROCm) → servidor `qwentts.cpp` (HTTP, Vulkan) → altavoces.
- **Estado: no funciona de principio a fin tal como está.** En una prueba hecha con el `.venv` actual y el mismo orden de imports que `main.py`, llama.cpp **aborta en la primera inferencia** con `rocBLAS error: Cannot read …/torch/lib/rocblas/library/TensileLibrary.dat … gfx1200` (ver §8.2–8.3). Con `ROCBLAS_TENSILE_LIBPATH=/opt/rocm/lib/rocblas/library` la inferencia sí funciona (verificado).
- El problema de las dependencias sin declarar **ya está corregido en el working tree, pero sin commitear** (ver §8.1).
- Fallo grave de lógica: con `chat_format="gemma"`, llama-cpp-python **descarta el system prompt**, así que la personalidad de Aigis nunca llega al modelo. Además usa un formato de turnos de Gemma 2/3, cuando el modelo es Gemma 4 (ver §8.7).

---

## 1. Visión general y arquitectura

### 1.1 Qué es

Es un asistente conversacional por voz que funciona entero en local. Escucha por el micrófono, detecta cuándo hablas, transcribe, decide si has terminado la frase, genera una respuesta con un LLM en el papel de Aigis y la dice con una voz clonada.

Hardware comprobado en esta máquina:

| Componente | Valor observado | Fuente |
|---|---|---|
| CPU | AMD Ryzen 7 7700X (16 hilos) | `rocminfo` (Marketing Name), `nproc` = 16 |
| GPU dedicada | AMD Radeon RX 9060 XT, `gfx1200`, 16304 MiB | `rocminfo`; log de `ggml_cuda_init` en una prueba con llama.cpp |
| GPU integrada | iGPU del 7700X, `gfx1036` | `rocminfo`; es la **única** GPU que ve torch (§8.2) |
| ROCm del sistema | paquetes `rocm-core`/`hip-runtime-amd`/`rocblas` **10.1** (Arch); `hipconfig --version` = 7.16; `libamdhip64.so.7` | `pacman -Q`, `/opt/rocm/.info/version` |
| Python | 3.12 (gestionado por uv 0.12.5) | `.python-version`, `.venv/pyvenv.cfg` |

> El usuario dijo "ROCm 7". El HIP del sistema tiene soname `.so.7` y versión 7.16, pero los paquetes de Arch se identifican como 10.1. No se ha comprobado cómo se corresponden esas dos numeraciones (**sin verificar**).

### 1.2 Pipeline

```mermaid
flowchart LR
    MIC["🎙️ Micrófono<br/>MicrofonoLocalAdaptador<br/>sounddevice, 16 kHz, float32, 512 muestras"]
    VAD["Silero VAD<br/>SileroVadAdaptador<br/>ONNX Runtime, CPU"]
    BUF["Buffer de voz<br/>+ grace period 0.5 s<br/>(main.py)"]
    STT["Whisper large-v3-turbo<br/>WhisperOnnxAdaptador<br/>optimum + ORT, CPU"]
    NAMO["Namo Turn Detector<br/>NamoAdaptador<br/>ONNX Runtime, CPU"]
    PARC["contexto_parcial<br/>(frase a medias)"]
    LLM["Gemma 4 12B Q5_K_M<br/>GemmaAdaptador<br/>llama.cpp: 18 capas en ROCm0, resto en CPU"]
    QT["cola_texto"]
    SYN["hilo_sintetizador"]
    TTS["qwentts.cpp tts-server<br/>HTTP :8081, Vulkan<br/>QwenTtsAdaptador"]
    QA["cola_audio"]
    REP["hilo_reproductor<br/>sd.play / sd.wait"]
    SPK["🔊 Altavoces"]

    MIC --> VAD --> BUF --> STT --> NAMO
    NAMO -- "confianza < 50" --> PARC --> NAMO
    NAMO -- "confianza ≥ 50" --> LLM
    LLM -- "frases (stream)" --> QT --> SYN
    SYN -- "POST /v1/audio/speech" --> TTS
    TTS -- "WAV s16 24 kHz" --> SYN
    SYN --> QA --> REP --> SPK
    REP -. "aigis_hablando = True:<br/>se descarta el micro" .-> BUF
```

### 1.3 Patrón de adaptadores

`src/aigis/adapters/` contiene una clase por cada componente externo (hardware o modelo). Cada clase encapsula la librería y el estado de ese componente, y expone al orquestador (`main.py`) un único método con tipos sencillos (arrays NumPy, `str`, `bool`/`dict`). Es una versión informal de *ports & adapters*: los comentarios lo llaman "Adaptador" y "Caso de Uso" (`MicrofonoLocalAdaptador.py:5`, `:21`). Esto es lo que da y lo que falta:

- **Lo que da:** `main.py` no sabe nada de ONNX, llama.cpp ni HTTP. La cola interna del micrófono, por ejemplo, queda oculta (`MicrofonoLocalAdaptador.py:11-12`), y el estado recurrente del VAD también (`SileroVadAdaptador.py:10-12`).
- **Lo que falta:** no hay interfaces abstractas (ni `Protocol` ni ABC), así que no se puede cambiar un adaptador por otro sin tocar `main.py`. Tampoco hay tests. Los adaptadores se instancian directamente en `main.py:48-53`, a nivel de módulo.
- El paquete `adapters/` no tiene `__init__.py`: es un *namespace package*, y por eso se resuelve solo si `src/aigis/` está en `sys.path` (§7).

---

## 2. Adaptadores en detalle

| Adaptador | Modelo y origen | Dispositivo | Interfaz pública | Entrada | Salida |
|---|---|---|---|---|---|
| `MicrofonoLocalAdaptador` | — (PortAudio vía `sounddevice`) | Tarjeta de sonido por defecto | `escuchar()` → generador | — | `np.ndarray` float32 1-D de 512 muestras, 16 kHz, mono |
| `SileroVadAdaptador` | `RUTA_SILERO` = `~/models/silero_vad.onnx` (v5) | CPU (ORT sin providers explícitos) | `procesar(chunk) -> bool` | float32 (512,) @16 kHz | `True` si p(voz) > `UMBRAL_VAD` |
| `WhisperOnnxAdaptador` | `RUTA_WHISPER_DIR` = `~/models/whisper-large` (export ONNX de `unsloth/whisper-large-v3-turbo`) | CPU (`CPUExecutionProvider`) | `transcribir(audio) -> str` | float32 1-D @16 kHz, longitud libre | texto en español, o `""` |
| `NamoAdaptador` | ONNX `RUTA_NAMO`; tokenizer de Hugging Face `videosdk-live/Namo-Turn-Detector-v1-Multilingual` | CPU | `evaluar_turno(texto) -> dict` | `str` | `{"es_completo", "confianza_completo", "confianza_incompleto"}` (porcentajes) |
| `GemmaAdaptador` | `RUTA_LLM` = `~/models/gemma-4-12b-it-Q5_K_M.gguf` | 18 capas en GPU (ROCm0 = RX 9060 XT), el resto en CPU con 4 hilos | `pensar_y_hablar(prompt) -> Generator[str]` | `str` | trozos de texto en streaming |
| `QwenTtsAdaptador` | Servidor externo `qwentts.cpp` (talker 0.6B base Q8_0 + tokenizer 12 Hz Q8_0); latentes de voz `.spk`/`.rvq` | GPU vía Vulkan (en el servidor) | `sintetizar(texto) -> (np.ndarray, int)` | `str` | `int16` mono y sample rate (24000) |

### 2.1 `MicrofonoLocalAdaptador` (`src/aigis/adapters/MicrofonoLocalAdaptador.py`)

- El constructor recibe `frecuencia=16000, chunk_size=512, canales=1` (`:7`). **`main.py:48` lo instancia sin argumentos**, así que se ignoran `FRECUENCIA`, `CHUNK_SIZE` y `CANALES` del `.env` (coinciden con los valores por defecto por casualidad).
- Abre `sd.InputStream(samplerate, channels, blocksize=chunk_size, dtype=float32, callback)` (`:25-31`) sobre el dispositivo de entrada por defecto, porque no se pasa `device`.
- El callback aplana el bloque y lo mete en una `queue.Queue()` **sin límite** (`:14-17`). **Ignora el parámetro `status`**, así que los overflows del micro pasan sin aviso.
- `escuchar()` es un generador infinito que hace `yield cola.get()` (`:32-34`). El stream solo se cierra cuando el generador se recolecta.

### 2.2 `SileroVadAdaptador` (`src/aigis/adapters/SileroVadAdaptador.py`)

- Crea `ort.InferenceSession(ruta)` (`:11`) y un estado `np.zeros((2,1,128), float32)` (`:12`).
- `procesar()` le pasa al modelo `input` (1, N), `sr` (int64) y `state`, y actualiza el estado con `salidas[1]` (`:16-28`).
- Silero solo admite 8 y 16 kHz ([README de silero-vad](https://github.com/snakers4/silero-vad)). El wrapper oficial exige 512 muestras a 16 kHz y **antepone 64 muestras de contexto del chunk anterior** ([utils_vad.py](https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/utils_vad.py)). **El adaptador no añade ese contexto.** El modelo funciona, pero no recibe lo mismo que en la implementación de referencia. El impacto en la precisión aquí está **sin verificar**.
- El estado no se resetea nunca, ni entre turnos ni después de descartar audio mientras habla Aigis.

### 2.3 `WhisperOnnxAdaptador` (`src/aigis/adapters/WhisperOnnxAdaptador.py`)

- `AutoProcessor.from_pretrained(ruta)` y `ORTModelForSpeechSeq2Seq.from_pretrained(ruta, provider="CPUExecutionProvider", use_merged=False)` (`:9-14`). `use_merged=False` usa `encoder_model.onnx`, `decoder_model.onnx` y `decoder_with_past_model.onnx`, que existen en `~/models/whisper-large/`.
- El modelo es `unsloth/whisper-large-v3-turbo` (`~/models/whisper-large/config.json`: `_name_or_path`, 32 capas de encoder y 4 de decoder). El mensaje "Cargando Whisper Turbo ONNX" (`:7`) es correcto; el nombre de la carpeta, `whisper-large`, confunde.
- `transcribir()` calcula features con `return_tensors="pt"` (`:18-23`), así que **necesita torch** (en CPU), y llama a `generate(..., language="es")` (`:25-29`).
- Postproceso (`:32-39`): sustituye "Aegis" e "Iris" por "Aigis" y descarta el texto **entero** si contiene alguna de estas cadenas: `"gracias por ver"`, `"suscríbe"`, `"amén"`, `"un gran honor"`, `"subtítulos"` o `"gracias."`. **Fallo:** cualquier frase real que contenga "gracias." (por ejemplo, "Vale, muchas gracias.") se descarta sin aviso.
- Instalado: `onnxruntime` 1.29.0 solo trae `AzureExecutionProvider` y `CPUExecutionProvider` (comprobado con `ort.get_available_providers()`). No hay aceleración GPU para ONNX.

### 2.4 `NamoAdaptador` (`src/aigis/adapters/NamoAdaptador.py`)

- El tokenizer se descarga y cachea desde Hugging Face con un id fijo en el código (`:9`). Ya está en `~/.cache/huggingface/hub/models--videosdk-live--Namo-Turn-Detector-v1-Multilingual`. En un equipo limpio, el primer arranque necesita red.
- `ort.InferenceSession(ruta_modelo)` (`:11`). El ONNX ocupa unos 1.2 GB.
- `evaluar_turno()` aplica softmax a los logits `[incompleto, completo]` y devuelve porcentajes (`:30-43`). **La anotación de tipo `-> bool` (`:13`) es incorrecta**: devuelve un `dict`.
- Funciona sobre texto, no sobre audio. `main.py:156` compara `confianza_completo` (de 0 a 100) con `INT_CONFIANZA_NAMO=50`, lo que en la práctica equivale a `es_completo`.

### 2.5 `GemmaAdaptador` (`src/aigis/adapters/GemmaAdaptador.py`)

- `Llama(model_path, n_gpu_layers=18, n_ctx=max_tokens, chat_format="gemma", verbose=False, n_threads=4)` (`:8-15`).
- El GGUF es **Gemma 4** 12B (metadatos: `general.architecture = gemma4`, `block_count = 48`, plantilla con tokens `<|turn>`, de Unsloth). Con `n_gpu_layers=18` se suben a ROCm0 solo las capas 30-47; las capas 0-29 van a CPU (visto en el log `load_tensors` de una prueba con `verbose=True`). El archivo pesa 8.4 GB y la GPU tiene 16 GB, así que probablemente cabe entero. Falta medir cuánta VRAM deja libre el servidor TTS (**sin verificar**).
- `n_threads=4` en una CPU de 8 núcleos / 16 hilos.
- llama.cpp detecta dos dispositivos ROCm (RX 9060 XT e iGPU `gfx1036`), pero solo usa `ROCm0` (log: `llama_prepare_model_devices: using device ROCm0 (AMD Radeon RX 9060 XT)`).
- System prompt con la personalidad (`:16-28`). Historial en `self.context`, que **crece sin límite** (`:31`, `:46`).
- `pensar_y_hablar()` usa `create_chat_completion(stream=True)` y emite `delta.content` (`:34-44`).
- Problemas graves en §8.7 (el system prompt se descarta y el formato de chat no corresponde a Gemma 4) y §8.8 (`n_ctx` = `max_tokens` = 1000 → `ValueError` al llenarse).

### 2.6 `QwenTtsAdaptador` (`src/aigis/adapters/QwenTtsAdaptador.py`)

- Constructor (`:9-32`): lee `.spk` y `.rvq`, los pasa a base64 y hace `POST {url}/v1/audio/voices` con `{"name": "aigis_voice", "ref_text": texto_semilla, "spk_b64", "rvq_b64"}`. La URL por defecto es `http://localhost:8080` (`:9`), que en esta máquina es Nextcloud (§8.4). `main.py` le pasa `URL_SERVIDOR_TTS`.
- `sintetizar()` (`:34-57`) hace `POST {url}/v1/audio/speech` con `{"input", "voice": "aigis_voice", "response_format": "wav", "temperature": 0.7}`, lee el WAV con `wave` y devuelve `np.frombuffer(..., int16)` y el sample rate. El servidor genera WAV s16 a 24000 Hz (`~/qwentts.cpp/src/tts-server.h:277`). Si hay error, devuelve `(np.array([]), 24000)` (`:57`).
- `requests.post` **no lleva `timeout`** (`:28`, `:44`). Importa `sounddevice` sin usarlo (`:1`).
- Si el servidor no responde al arrancar, `requests` lanza `ConnectionError` en el constructor y `main.py` termina con traceback, porque no hay manejo de errores.

---

## 3. Funcionamiento de `src/aigis/main.py`

### 3.1 Arranque

1. Variables de entorno de PyTorch/ROCm (`:2-5`: `PYTORCH_ALLOC_CONF`, `TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL`, `PYTORCH_TUNABLEOP_ENABLED`, `MIOPEN_FIND_MODE`). Son restos de cuando el TTS corría en torch: hoy ningún código hace cómputo GPU con torch.
2. `import llama_cpp` **antes de todo lo demás** (`:7-10`). Es el arreglo temporal del choque de runtimes HSA (§8.3). Es el cambio sin commitear de `main.py` (`git diff`: +5 líneas).
3. Imports de los adaptadores con `from adapters.X import …` (`:18-23`), y después `sounddevice` y `torch` (`:26-27`).
4. `load_dotenv()` (`:29`). python-dotenv busca el `.env` subiendo desde el directorio del archivo que lo llama (`.venv/…/dotenv/main.py:361-370`), así que encuentra el `.env` de la raíz desde cualquier cwd.
5. Lectura de configuración (`:31-44`) con `int()`/`float()` directos: si falta una variable, falla con `TypeError` sin un mensaje claro.
6. Instancia los 6 adaptadores (`:48-53`), crea `cola_texto`/`cola_audio` (`:56-57`) y arranca dos hilos daemon (`:98-101`).

### 3.2 Bucle principal de escucha (`:117-185`)

Por cada chunk de 512 muestras (32 ms):

1. **Bloqueo de autoescucha (`:119-123`).** Si `aigis_hablando` o alguna de las dos colas no está vacía, se descarta el chunk y se resetean `estado_voz`, `buffer_conversacion` y `silence_start_time`. **No se resetea `contexto_parcial`.**
2. **VAD (`:125`)**: `hay_voz = vad.procesar(chunk)`.
3. **Con voz (`:127-131`)**: pasa a `estado_voz=True`, añade el chunk al buffer y anula el temporizador de silencio. No hay *pre-roll*: el chunk en el que arranca la voz es el primero que se guarda, así que se pueden perder los primeros milisegundos de la frase.
4. **Silencio durante una locución (`:133-139`)**: sigue acumulando audio. Arranca el temporizador en el primer chunk de silencio y, si pasan más de `GRACE_PERIOD` segundos (0.5 s) sin voz, cierra la locución.
5. **Cierre de locución (`:139-149`)**: concatena el buffer y descarta lo que dure menos de 0.5 s (`:144`). Como el buffer ya incluye el grace period de silencio, este filtro casi nunca descarta nada. Transcribe y descarta si el texto sale vacío.
6. **Detección de turno (`:152-156`)**: `frase_a_evaluar = contexto_parcial + " " + texto`.
   - **Turno completo** (`confianza_completo ≥ INT_CONFIANZA_NAMO`): pasa al LLM y vacía `contexto_parcial` (`:181`).
   - **Frase a medias** (`:182-184`): guarda `contexto_parcial = frase_a_evaluar` y vuelve a escuchar. **No hay timeout**: si el usuario no vuelve a hablar, la frase a medias se queda pendiente para siempre.

### 3.3 Streaming del LLM partido en frases (`:160-180`)

- Itera los trozos de `llm.pensar_y_hablar()` **en el hilo principal**: mientras el LLM genera, no se consume el micrófono y la cola interna del micro crece sin límite.
- Corta la frase cuando **el trozo** contiene `.`, `?`, `!` o `\n` y la frase acumulada pasa de 20 caracteres (`:162`, `:169`). Como el corte se hace en la frontera del trozo y no en el signo, lo que venga detrás del signo dentro del mismo trozo se queda en la frase actual. Los decimales y abreviaturas ("3.5", "Sr.") también disparan el corte.
- `limpiar_texto()` (`:103-107`) elimina `* # _ \` > ~` y colapsa espacios. **No elimina `<`, `|` ni tokens especiales**, y Gemma 4 puede emitir `<|channel>thought\n<channel|>` (§8.7), que acabaría leyéndose en voz alta.
- El resto final de texto se encola en `:176-178`.

### 3.4 Doble cola e hilos (`:55-101`)

```
hilo principal ──put(frase)──▶ cola_texto ──▶ hilo_sintetizador ──HTTP──▶ tts-server
                                                   │
                                                   └──put((audio,sr))──▶ cola_audio ──▶ hilo_reproductor ──sd.play/sd.wait──▶ altavoz
```

- `hilo_sintetizador` (`:59-75`): llama a `torch.cuda.set_device(0)` si hay GPU (`:61-62`), consume `cola_texto` y, al recibir `None`, propaga `None` a `cola_audio` y termina.
- `hilo_reproductor` (`:77-96`): pone `aigis_hablando = True`, reproduce de forma bloqueante y, en el `finally`, si las dos colas están vacías, pone `aigis_hablando = False`.

### 3.5 Condiciones de carrera y puntos frágiles

| # | Problema | Dónde | Efecto |
|---|---|---|---|
| R1 | `aigis_hablando` es un global sin lock. La comprobación "colas vacías → False" (`:95-96`) no es atómica respecto al sintetizador: este puede haber hecho `cola_texto.get()` (cola vacía) y estar sintetizando la siguiente frase mientras `cola_audio` también está vacía. | `main.py:84-96`, `:119` | Entre dos frases, el hilo principal puede volver a escuchar mientras queda audio por reproducir. Si el usuario habla en ese hueco, se mezclan turnos. |
| R2 | El sintetizador saca el elemento de `cola_texto` **antes** de terminar el HTTP. Durante la primera síntesis, ambas colas están vacías y `aigis_hablando` sigue en `False`. | `:65-71`, `:119` | La misma ventana que R1. Solo protege que el LLM se ejecute en el hilo principal (no se lee el micro mientras genera). |
| R3 | No hay "cola de enfriamiento" tras reproducir: en cuanto termina `sd.wait()` se vuelve a escuchar. | `:89-96` | El eco o reverberación final de la voz de Aigis puede activar el VAD. **Sin verificar** en la práctica. |
| R4 | La cola del micro no tiene límite y no se vacía al terminar de hablar Aigis. El backlog acumulado durante la generación del LLM se consume y se descarta mientras las colas tienen elementos. | `MicrofonoLocalAdaptador.py:12`; `main.py:119-123` | Tras la respuesta, el bucle procesa audio "viejo" hasta ponerse al día. Funciona porque descartar es rápido, pero la latencia percibida depende de ello. |
| R5 | `torch.cuda.set_device(0)` en un hilo que no usa torch. **Verificado:** el único dispositivo que ve torch 2.6.0+rocm6.1 es `0: AMD Radeon Graphics gfx1036` (la iGPU). | `main.py:61-62` | Inicializa sin motivo un contexto HIP de ROCm 6.1 sobre la iGPU. Se puede eliminar (junto con `import torch` en `main.py:27`). |
| R6 | Las excepciones del hilo principal distintas de `KeyboardInterrupt` (por ejemplo, el `ValueError` de contexto lleno de llama.cpp o un fallo de Whisper) no se capturan. | `main.py:117`, `:187` | Matan el proceso, y los hilos daemon mueren sin limpiar nada. |
| R7 | Apagado con Ctrl+C: solo se captura durante el bucle. Un Ctrl+C durante la carga de modelos (`:48-53`) da traceback. Tras el Ctrl+C se espera a que se reproduzca **todo** el audio pendiente (`t_repr.join()`), y los `del llm` / `del tts` no aportan nada. El generador del micro no se cierra explícitamente. | `:187-193` | Apagado lento o sucio. Si el Ctrl+C llega durante el streaming del LLM, el historial se queda con un mensaje `user` sin respuesta `assistant` (`GemmaAdaptador.py:31` frente a `:46`). |
| R8 | Si falla la síntesis, se encola `(np.array([]), 24000)` y `sd.play` recibe un array vacío. | `QwenTtsAdaptador.py:57`, `main.py:88` | Comportamiento de `sd.play` con un array vacío **sin verificar** (lo captura el `except` de `:90`). |
| R9 | `sd.play()` detiene cualquier reproducción previa y "no se puede usar para reproducciones solapadas" ([doc de sounddevice](https://python-sounddevice.readthedocs.io/en/latest/api/convenience-functions.html)). Aquí solo la llama un hilo, así que hoy no hay problema, pero no se debe llamar desde otro hilo. | `main.py:88` | — |
| R10 | Los hilos arrancan (`:100-101`) antes de que existan `aigis_hablando` y el resto del estado (`:109-113`). | `main.py:98-113` | Es benigno porque el reproductor escribe antes de leer, pero es frágil. |

---

## 4. Configuración (`.env`)

El `.env` está en la raíz y lo ignora git (`.gitignore:4`, `*.env`). No contiene secretos.

| Variable | Valor actual | Qué hace | Quién la usa |
|---|---|---|---|
| `FRECUENCIA` | `16000` | Sample rate del pipeline | `main.py:34` → `SileroVadAdaptador` (`main.py:49`), `WhisperOnnxAdaptador` (`main.py:50`), filtro de 0.5 s (`main.py:144`). **No se pasa al micrófono** (`main.py:48`). |
| `CHUNK_SIZE` | `512` | Tamaño de bloque del micro | Se lee en `main.py:35` y **no se usa** (el micro tiene 512 por defecto, `MicrofonoLocalAdaptador.py:7`) |
| `CANALES` | `1` | Canales del micro | Se lee en `main.py:36` y **no se usa** |
| `RUTA_SILERO` | `/home/david/models/silero_vad.onnx` | Modelo VAD | `main.py:31` → `SileroVadAdaptador.py:11` |
| `RUTA_WHISPER_DIR` | `/home/david/models/whisper-large` | Directorio del export ONNX de Whisper | `main.py:32` → `WhisperOnnxAdaptador.py:9-10` |
| `RUTA_NAMO` | `/home/david/models/Namo-Turn-Detector-v1-Multilingual.onnx` | Modelo de detección de turno | `main.py:33` → `NamoAdaptador.py:11` |
| `GRACE_PERIOD` | `0.5` | Segundos de silencio antes de cerrar la locución | `main.py:37`, `:138` |
| `UMBRAL_VAD` | `0.55` | Umbral de probabilidad de voz | `main.py:38` → `SileroVadAdaptador.py:30` |
| `RUTA_LLM` | `/home/david/models/gemma-4-12b-it-Q5_K_M.gguf` | GGUF del LLM | `main.py:39` → `GemmaAdaptador.py:9` |
| `LLM_MAX_TOKENS` | `1000` | Se usa a la vez como `n_ctx` **y** como `max_tokens` | `main.py:40` → `GemmaAdaptador.py:11`, `:36` |
| `INT_CONFIANZA_NAMO` | `50` | Umbral (en %) para considerar el turno completo | `main.py:41`, `:156` |
| `RUTA_SPK` | `/home/david/codes/Aigis/src/aigis/assets/btl_pc_07.spk` | Embedding de hablante (voz clonada) | `main.py:42` → `QwenTtsAdaptador.py:15` |
| `RUTA_RVQ` | `/home/david/codes/Aigis/src/aigis/assets/btl_pc_07.rvq` | Códigos RVQ de referencia (ICL) | `main.py:43` → `QwenTtsAdaptador.py:17` |
| `URL_SERVIDOR_TTS` | `http://localhost:8081` | URL del servidor `qwentts.cpp` | `main.py:44` → `QwenTtsAdaptador.py:11` |

Hay además valores fijos en el código que deberían estar en la configuración: `TEXTO_DE_LA_SEMILLA` (`main.py:45`), `n_gpu_layers=18` y `n_threads=4` (`GemmaAdaptador.py:10`, `:14`), `temperature=0.7` (`QwenTtsAdaptador.py:40`), `language="es"` (`WhisperOnnxAdaptador.py:28`), el id de HF del tokenizer de Namo (`NamoAdaptador.py:9`) y el nombre de voz `aigis_voice` (`QwenTtsAdaptador.py:12`).

No hay `.env.example` en el repo.

---

## 5. Dependencias y entorno

### 5.1 `pyproject.toml` (working tree)

- `dependencies` (`pyproject.toml:10-19`): `llama-cpp-python>=0.3.38`, `optimum-onnx>=0.1.0`, `python-dotenv>=1.2.4`, `qwen-tts>=0.1.1`, `sounddevice>=0.5.6`, `torch>=2.6.0`, `torchaudio>=2.6.0` y `torchvision>=0.21.0`.
- **Diferencia con HEAD** (`git diff pyproject.toml`): el working tree **añade** `llama-cpp-python`, `optimum-onnx`, `python-dotenv` y `sounddevice` (+4 líneas). `uv.lock` se ha regenerado en consecuencia (+153 líneas: entra `llama-cpp-python` 0.3.38, `optimum` 2.1.0, `optimum-onnx` 0.1.0, `onnx` 1.23.2, `python-dotenv` 1.2.4, `sounddevice` 0.5.6, `diskcache` y `ml-dtypes`). `uv lock --check --offline` confirma que lock y pyproject están sincronizados.
- `[project.scripts] ai-larping = "ai_larping:main"` (`:21-22`): apunta a un módulo que ya no existe (§8.5).
- `[[tool.uv.index]] url = "https://download.pytorch.org/whl/rocm6.1"` (`:24-25`): índice **sin nombre y sin `explicit = true`**. Por eso uv no solo saca torch de ahí: según `uv.lock`, también `numpy` 2.5.2 (`uv.lock:830-832`) y `requests` **2.28.1** (`uv.lock:1554-1556`, una versión antigua) vienen del índice de PyTorch. La [guía de uv para PyTorch](https://docs.astral.sh/uv/guides/integration/pytorch/) recomienda un índice con nombre, `explicit = true`, y fijar `torch` con `[tool.uv.sources]`.
- Los metadatos de `authors` contienen datos personales (omitidos aquí).

### 5.2 Imports reales frente a dependencias declaradas frente a `.venv`

| Paquete importado | Dónde | Declarado en pyproject (WT) | En `uv.lock` (WT) | Instalado en `.venv` | Comentario |
|---|---|---|---|---|---|
| `llama_cpp` | `main.py:10`, `GemmaAdaptador.py:1`, `prueba.py` | Sí (solo en WT) | 0.3.38 (sdist de PyPI) | 0.3.38, **compilado con HIP** (enlaza `/opt/rocm`) | Ver §8.1: el lock solo tiene el sdist |
| `sounddevice` | `main.py:26`, micro, TTS, scripts | Sí (solo en WT) | 0.5.6 | 0.5.6 | |
| `dotenv` | `main.py:17` | Sí (solo en WT) | 1.2.4 | 1.2.4 | |
| `optimum.onnxruntime` | `WhisperOnnxAdaptador.py:3` | Sí, como `optimum-onnx` (solo en WT) | optimum 2.1.0 / optimum-onnx 0.1.0 | Igual | `optimum-onnx` **no** depende de `onnxruntime` (`uv.lock`, entrada `optimum-onnx`) |
| `onnxruntime` | Silero, Namo, optimum, `prueba*.py` | **No** | 1.29.0, **solo como dependencia de `qwen-tts`** | 1.29.0 | Si se quita `qwen-tts`, desaparece `onnxruntime` y se rompen VAD, Namo y Whisper |
| `transformers` | Whisper, Namo, `pruebaTURNS.py` | **No** | 4.57.3 (transitiva) | 4.57.3 | |
| `numpy` | todos | **No** | 2.5.2 (transitiva, desde el índice rocm6.1) | 2.5.2 | |
| `requests` | `QwenTtsAdaptador.py:3` | **No** | 2.28.1 (transitiva, desde el índice rocm6.1) | 2.28.1 | |
| `torch` | `main.py:27`; implícito en Whisper (`return_tensors="pt"`) y en optimum | Sí | 2.6.0+rocm6.1 | 2.6.0+rocm6.1 | Solo se necesita en CPU |
| `torchaudio`, `torchvision` | **ningún import** | Sí | 2.6.0+rocm6.1 / 0.21.0+rocm6.1 | Igual | `torchaudio` lo arrastra `qwen-tts` |
| `qwen_tts` | **ningún import** (`grep` en `src/` y `prueba*.py`) | Sí | 0.1.1 | 0.1.1 | Ya no hace falta: el TTS va por HTTP |

Hay instaladas otras cosas que vienen de `qwen-tts` (gradio, librosa, accelerate, soundfile, sox…).

---

## 6. Servicios externos: servidor TTS `qwentts.cpp`

### 6.1 Qué es y dónde está

- Repo: `~/qwentts.cpp` (origen `https://github.com/ServeurpersoCom/qwentts.cpp`, commit `a8a7716`, binario `qwentts.cpp a8a7716 (2026-08-07)`). Es un port en C++17/GGML de Qwen3-TTS 12 Hz con un servidor HTTP compatible con OpenAI (`~/qwentts.cpp/README.md:1-27`).
- Binario: `~/qwentts.cpp/build/tts-server`. Compilado con `GGML_VULKAN=ON` (`build/CMakeCache.txt:617`) y enlazado a `libggml-vulkan.so.0` y `libvulkan.so.1` (`ldd`). Para compilarlo: `./buildvulkan.sh` (`README.md:36`).
- Modelos: `~/models/qwentts/qwen-talker-0.6b-base-Q8_0.gguf` (≈ 990 MB) y `~/models/qwentts/qwen-tokenizer-12hz-Q8_0.gguf` (≈ 290 MB).
- Qué GPU usa Vulkan (la RX 9060 XT o la iGPU): **sin verificar**. `vulkaninfo` no está disponible.

### 6.2 Cómo se arranca

Opciones (`./build/tts-server --help`, `tools/tts-server.cpp:44-60`): `--model` y `--codec` son obligatorias. Opcionales: `--alias`, `--host` (por defecto `127.0.0.1`), `--port` (**por defecto `8080`**, `tools/tts-server.cpp:50`), `--lang` (por defecto `auto`, `:70`), `--max-batch`, `--no-fa`, `--clamp-fp16` y `--codec-chunk-dur`.

Proceso que está corriendo ahora mismo en la máquina (PID 522526, cwd `~/qwentts.cpp`, lo arrancó el usuario):

```bash
cd ~/qwentts.cpp
./build/tts-server \
    --model /home/david/models/qwentts/qwen-talker-0.6b-base-Q8_0.gguf \
    --codec /home/david/models/qwentts/qwen-tokenizer-12hz-Q8_0.gguf \
    --port 8081
```

Comprobación: `curl http://127.0.0.1:8081/health` → `{"status":"ok"}`.

### 6.3 Endpoints

Lista completa en `~/qwentts.cpp/src/tts-server.h:11-19` y rutas en `:566-576`: `POST /v1/audio/speech`, `GET /v1/models`, `GET|POST /v1/audio/voices`, `DELETE /v1/audio/voices/{name}` y `GET /health`.

El adaptador usa estos dos:

| Endpoint | Body enviado por Aigis | Comportamiento del servidor |
|---|---|---|
| `POST /v1/audio/voices` | `{"name":"aigis_voice","ref_text":TEXTO_DE_LA_SEMILLA,"spk_b64":…,"rvq_b64":…}` | Valida que `.spk` sea un múltiplo de 4 bytes (float32) y que `.rvq` se decodifique como un flujo de códigos empaquetado. Guarda la voz **en memoria** y, si se registra otra vez con el mismo nombre, la sustituye (`tools/tts-server.cpp:138-190`). Si falla, responde 400 (`src/tts-server.h:448-452`). |
| `POST /v1/audio/speech` | `{"input":frase,"voice":"aigis_voice","response_format":"wav","temperature":0.7}` | Busca la voz registrada. Si hay `ref_text` y códigos, hace clonación ICL (`tools/tts-server.cpp:236-258`). Con un modelo *base* sin speakers, una voz desconocida devuelve `unknown voice` (`:262`). Responde `audio/wav` s16 a 24 kHz (`src/tts-server.h:277-278`). |

### 6.4 Registro de la voz con los latentes

- `src/aigis/assets/btl_pc_07.wav` (≈ 800 KB, **ignorado por git** con `*.wav`) es el audio de referencia. A partir de él se generaron con `qwen-codec --talker` (`~/qwentts.cpp/README.md:90-104`):
  - `btl_pc_07.spk` (4096 B = 1024 floats, el embedding de hablante). 1024 cuadra con el talker 0.6B; que no valga para el de 1.7B es una inferencia **sin verificar**.
  - `btl_pc_07.rvq` (2332 B, los códigos RVQ de la referencia).
- Los dos están **en git** (`git ls-files`) aunque `.gitignore:7-8` los ignora: se añadieron en `d99bc34`.
- `ref_text` debe ser la transcripción del WAV de referencia para que la clonación ICL funcione bien. Que `TEXTO_DE_LA_SEMILLA` (`main.py:45`, en inglés) coincida con lo que se oye en `btl_pc_07.wav` está **sin verificar**.
- **Fragilidad:** el registro es en memoria y solo se hace en el constructor del adaptador. Si el servidor se reinicia con Aigis en marcha, todas las síntesis fallan con `unknown voice` hasta reiniciar Aigis. Ahora mismo `GET /v1/audio/voices` devuelve `aigis_voice` registrada (de una ejecución anterior).

---

## 7. Cómo arrancarlo paso a paso

### 7.1 Por qué `uv run src/aigis/main.py` y no `python -m aigis.main`

- `main.py` importa con `from adapters.X import …` (`main.py:18-23`). `adapters` es un namespace package en `src/aigis/adapters/` (sin `__init__.py`).
- Con `uv run src/aigis/main.py`, Python mete en `sys.path[0]` el directorio del script (`src/aigis/`), así que `adapters` se resuelve. Verificado: con cwd en `src/aigis`, `importlib.util.find_spec('adapters')` → `_NamespacePath(['…/src/aigis/adapters'])`.
- Con `python -m aigis.main`, el paquete `aigis` se encuentra (el `.venv` tiene `aigis.pth` → `/home/david/codes/Aigis/src`), pero `sys.path[0]` es el cwd y `adapters` **no** es un módulo de primer nivel. Verificado: desde la raíz, `find_spec('adapters')` → `None`, así que daría `ModuleNotFoundError: No module named 'adapters'`.
- Arreglo propuesto: imports relativos o absolutos (`from aigis.adapters.X import …`), un `__init__.py` en `adapters/` y una función `main()` con un `[project.scripts] aigis = "aigis.main:main"`.

### 7.2 Pasos desde cero

```bash
# 0) Requisitos del sistema: ROCm en /opt/rocm (HIP + rocBLAS con gfx1200), Vulkan, PortAudio, uv.

# 1) Modelos en ~/models (rutas del .env):
#    silero_vad.onnx, whisper-large/ (export ONNX de whisper-large-v3-turbo con decoder_with_past),
#    Namo-Turn-Detector-v1-Multilingual.onnx, gemma-4-12b-it-Q5_K_M.gguf,
#    qwentts/qwen-talker-0.6b-base-Q8_0.gguf, qwentts/qwen-tokenizer-12hz-Q8_0.gguf
#    (los GGUF de TTS están en https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF, según el README de qwentts.cpp)

# 2) Servidor TTS (en otra terminal). El puerto 8080 está ocupado por Nextcloud: usar 8081.
cd ~/qwentts.cpp
./build/tts-server \
  --model ~/models/qwentts/qwen-talker-0.6b-base-Q8_0.gguf \
  --codec ~/models/qwentts/qwen-tokenizer-12hz-Q8_0.gguf \
  --port 8081
curl -s http://127.0.0.1:8081/health      # → {"status":"ok"}

# 3) Entorno Python. OJO: en un entorno nuevo, llama-cpp-python se compila desde el sdist y,
#    sin CMAKE_ARGS, sale solo para CPU (ver §8.1). Doc oficial: CMAKE_ARGS="-DGGML_HIP=on".
cd /home/david/codes/Aigis
CMAKE_ARGS="-DGGML_HIP=on" uv sync        # NO ejecutar con el pyproject de HEAD: desinstala paquetes (§8.1)

# 4) .env en la raíz con las variables de §4 (URL_SERVIDOR_TTS=http://localhost:8081)

# 5) Comprobar el micrófono por defecto
uv run src/aigis/scripts/listar_micros.py

# 6) Arrancar. Hoy, sin el workaround de rocBLAS, llama.cpp aborta en la primera respuesta (§8.2):
ROCBLAS_TENSILE_LIBPATH=/opt/rocm/lib/rocblas/library uv run src/aigis/main.py
```

`uv run` sincroniza el entorno antes de ejecutar, pero en modo **inexacto** (instala lo que falte y no desinstala lo que sobra). `uv sync`, en cambio, es **exacto** y elimina los paquetes extra ([doc de uv](https://docs.astral.sh/uv/concepts/projects/sync/)).

La variable `ROCBLAS_TENSILE_LIBPATH` del paso 6 es el workaround **verificado** en este análisis (§8.2). Lo ideal es meterla en `main.py` (`os.environ[...]` antes de `import llama_cpp`) o eliminar la causa (torch con ROCm).

---

## 8. Problemas conocidos

Leyenda de estado: ✅ confirmado · ❌ desmentido o matizado · ⚠️ parcialmente o sin verificar.

### 8.1 Dependencias sin declarar (`uv sync` las desinstala)

- **Causa:** `llama-cpp-python`, `sounddevice`, `python-dotenv` y `optimum-onnx` se instalaron con `uv pip install` (`INSTALLER` = `uv` en sus `dist-info`) y no estaban en `pyproject.toml`.
- **Estado: ✅ confirmado en HEAD, ya corregido en el working tree (sin commitear).** Sin ejecutar `uv sync`, se simuló con `uv sync --dry-run --frozen --offline`: con el `pyproject.toml` y el `uv.lock` de HEAD (copiados a un directorio temporal) contra este `.venv`, uv desinstalaría 9 paquetes: `llama-cpp-python`, `sounddevice`, `python-dotenv`, `optimum-onnx`, `optimum`, `onnx`, `ml-dtypes`, `diskcache` y `aigis`. Con el pyproject y el lock del working tree, el mismo dry-run solo reinstalaría el paquete local `aigis`.
- **Riesgos que siguen abiertos:**
  1. `onnxruntime`, `transformers`, `numpy` y `requests` se importan directamente pero solo llegan como dependencias transitivas (§5.2). `onnxruntime` depende de `qwen-tts`.
  2. `llama-cpp-python` figura en el lock solo como **sdist** de PyPI (`uv.lock`, entrada `llama-cpp-python`). Si uv alguna vez lo reinstala (otra máquina, caché borrada, cambio de versión), lo compilará **sin HIP** salvo que se pase `CMAKE_ARGS="-DGGML_HIP=on"` ([README de llama-cpp-python](https://github.com/abetlen/llama-cpp-python/blob/main/README.md)). El mismo README menciona wheels precompiladas con ROCm en `https://abetlen.github.io/llama-cpp-python/whl/rocm72`. Que exista una wheel para 0.3.38/cp312 y que soporte gfx1200 está **sin verificar**.
- **Solución:** commitear `pyproject.toml` y `uv.lock`, declarar `onnxruntime`, `transformers`, `numpy` y `requests`, y documentar o automatizar `CMAKE_ARGS` para el build de llama-cpp-python. Cómo fijarlo de forma declarativa en uv (variables de build por paquete) está **sin verificar**.

### 8.2 torch sin soporte para la GPU / error de rocBLAS `gfx1200`

- **Lo que dice el usuario:** torch 2.6.0+rocm6.1 no trae kernels rocBLAS para gfx1200 y sale `rocBLAS error: Cannot read TensileLibrary.dat … gfx1200`.
- **Verificado:**
  - `torch/lib/rocblas/library` solo contiene `TensileLibrary_*` para `gfx900`, `gfx906`, `gfx908`, `gfx90a`, `gfx942`, `gfx1030`, `gfx1100` y `gfx1101`, además de los `*_fallback.dat`. **No hay gfx1200.** ✅
  - torch 2.6.0+rocm6.1 **ni siquiera ve la RX 9060 XT**: `torch.cuda.device_count()` = 1 y ese dispositivo es la **iGPU gfx1036**. Un matmul en `cuda:0` falla con `HIP error: invalid device function`. Esto no aparecía en el contexto del usuario.
  - **El error del enunciado lo provoca llama.cpp, no torch.** Una prueba aislada (`import llama_cpp, torch`, como `main.py`, y luego `Llama(gemma, n_gpu_layers=18)` + `create_chat_completion`) aborta (*core dump*, exit 134) con:
    `rocBLAS error: Cannot read /home/david/codes/Aigis/.venv/lib/python3.12/site-packages/torch/lib/rocblas/library/TensileLibrary.dat: No such file or directory for GPU arch : gfx1200`.
    **Es decir: el `main.py` actual se cae en la primera respuesta del LLM.** ✅
- **Mecanismo** (ver también §8.3): el `librocblas.so.5` de `/opt/rocm`, que es el que usa llama.cpp, localiza su carpeta de kernels recorriendo con `dl_iterate_phdr` todas las librerías cargadas y quedándose con **la última** cuya ruta contenga `"rocblas."`, salvo que exista `ROCBLAS_TENSILE_LIBPATH` ([tensile_host.cpp de rocBLAS](https://raw.githubusercontent.com/ROCm/rocBLAS/develop/library/src/tensile_host.cpp)). Como torch se carga después y trae `torch/lib/librocblas.so`, esa ruta gana y rocBLAS busca kernels gfx1200 en la carpeta de torch.
- **Workaround verificado:** con `ROCBLAS_TENSILE_LIBPATH=/opt/rocm/lib/rocblas/library` la misma prueba termina con exit 0 y genera texto (`/opt/rocm/lib/rocblas/library` sí trae `gfx1200`). ✅
- **Solución propuesta por el usuario** (índice `https://download.pytorch.org/whl/rocm7.2`):
  - El índice existe y sirve `torch-2.14.1+rocm7.2-cp312-cp312-manylinux_2_28_x86_64.whl`. ✅ La guía de uv también lista esa URL.
  - **Ojo:** en ese índice, `torchaudio` llega solo hasta `2.11.0+rocm7.2` y `torchvision` hasta `0.29.1+rocm7.2`. Como `torchaudio` se fija a una versión concreta de torch y lo pide `qwen-tts` (y el pyproject), es probable que uv no resuelva torch 2.14.1 mientras `qwen-tts`/`torchaudio` sigan en las dependencias (**sin verificar**: no se ha ejecutado la resolución).
  - Que torch 2.14.1+rocm7.2 incluya kernels rocBLAS para gfx1200 está **sin verificar** (no se ha descargado la wheel).
- **Recomendación:** este proyecto **no hace ningún cómputo GPU con torch**: Whisper, Silero y Namo van en CPU con ONNX Runtime y el TTS es un servidor aparte. torch solo hace falta porque `optimum` depende de él y porque Whisper pide tensores `"pt"`. La solución más limpia es **cambiar a torch CPU** (`https://download.pytorch.org/whl/cpu`, donde existe `torch-2.14.1+cpu` para cp312, ✅), con índice `explicit = true` y `[tool.uv.sources]`, y **quitar `qwen-tts`, `torchaudio` y `torchvision`**. Así desaparecen de golpe §8.2 y §8.3: no quedaría ninguna librería ROCm de torch en el proceso. Pasar a rocm7.2 también sería viable, pero seguiría habiendo dos pilas ROCm en el mismo proceso.

### 8.3 Choque de runtimes ROCm (torch frente a llama.cpp)

- **Verificado con `readelf`/`ldd`/`nm`:**
  - `llama_cpp/lib/libggml-hip.so` tiene `RUNPATH $ORIGIN` y necesita `libhipblas.so.3`, `librocblas.so.5` y `libamdhip64.so.7`, que se resuelven a `/opt/rocm/lib/…`. Su `libhsa-runtime64.so.1` también viene de `/opt/rocm`.
  - torch trae sus propias `libamdhip64.so` (SONAME `.so.6`), `librocblas.so` (SONAME `.so.4`), `libhipblas.so` y **`libhsa-runtime64.so` con SONAME `libhsa-runtime64.so.1`**, el mismo SONAME que la del sistema.
  - `/opt/rocm/lib/libamdhip64.so.7` necesita `hsa_amd_external_semaphore_handle_close@ROCR_1`. La HSA de `/opt/rocm` lo exporta; **la de torch no**.
- **Reproducido:** `import torch, llama_cpp` → `RuntimeError: Failed to load shared library '…/llama_cpp/lib/libllama.so': /opt/rocm/lib/libamdhip64.so.7: undefined symbol: hsa_amd_external_semaphore_handle_close, version ROCR_1`. ✅ Al haber ya cargada una librería con SONAME `libhsa-runtime64.so.1` (la de torch), el enlazador dinámico la reutiliza.
- **Arreglo temporal:** `import llama_cpp` antes que torch (`main.py:7-10`). Con ese orden, el import funciona ✅, pero en `/proc/self/maps` quedan **las dos pilas cargadas a la vez**: HIP, hipBLAS, rocBLAS y HSA tanto de torch (6.1) como de `/opt/rocm`.
- **"El rocBLAS que usa llama.cpp es el de torch por interposición de símbolos":** ❌ **matizado.** Con `LD_DEBUG=bindings` se ve que todos los símbolos `rocblas_*` que pide `/opt/rocm/lib/libhipblas.so.3` se enlazan a **`/opt/rocm/lib/librocblas.so.5`** (1147 enlaces) y ninguno a la `librocblas.so` de torch. No hay interposición de símbolos. Lo que sí ocurre es que el rocBLAS del sistema **carga los kernels Tensile de la carpeta de torch**, por el mecanismo de `dl_iterate_phdr` de §8.2. El síntoma es el mismo y la causa es otra.
- **Solución:** como en §8.2: torch CPU (lo mejor), o al menos `ROCBLAS_TENSILE_LIBPATH` fijado en `main.py` antes de importar nada. Mantener `import llama_cpp` primero mientras torch siga siendo la variante ROCm.

### 8.4 Puerto ocupado (8080)

- **Verificado:** `ss -ltnp` muestra `0.0.0.0:8080` en escucha y `docker ps` muestra `server-app-1  nextcloud:apache  0.0.0.0:8080->80/tcp`. `curl :8080/` → `302 /login` (Nextcloud). ✅
- `tts-server` usa 8080 por defecto (`tools/tts-server.cpp:50`), y también el ejemplo del README (`README.md:139`) y `examples/server.sh`.
- El `.env` tiene `URL_SERVIDOR_TTS=http://localhost:8081` ✅ y el servidor que está corriendo escucha en `127.0.0.1:8081` ✅. Pero **el valor por defecto del adaptador es `http://localhost:8080`** (`QwenTtsAdaptador.py:9`): sin esa variable en el `.env`, Aigis hablaría con Nextcloud (respuestas 302/HTML).
- **Solución:** cambiar el valor por defecto del adaptador a 8081 o hacer obligatoria la variable. Comprobar `/health` al arrancar.

### 8.5 Restos del nombre antiguo ("AI-larping")

- **Historia (git):** `src/ai_larping/` (commit `6b79676`) → `src/Aigis/` (`729d6df`) → `src/aigis/` (`d99bc34`). ✅
- `.venv/bin/activate.fish:82` → `set -gx VIRTUAL_ENV '/home/david/codes/AI-larping/.venv'`. ✅ Lo mismo pasa en `activate:81`, `activate.csh:34`, `activate.nu:72` y `activate.bat:29`, y en el `prompt = ai-larping` de `.venv/pyvenv.cfg`.
- **Más grave que lo que decía el usuario:** 49 scripts de `.venv/bin` (`hf`, `huggingface-cli`, `fastapi`, `httpx`, …) tienen el shebang `#!/home/david/codes/AI-larping/.venv/bin/python3`, que ya no existe, y no se pueden ejecutar directamente. ✅
- `[project.scripts] ai-larping = "ai_larping:main"` (`pyproject.toml:21-22`) genera `.venv/bin/ai-larping`, que hace `from ai_larping import main` → `ModuleNotFoundError: No module named 'ai_larping'` (verificado). ✅
- `qwen-tts` (Python): **ningún archivo lo importa** (`grep` en `src/` y en los scripts de la raíz). ✅ Se puede quitar, pero hay que declarar antes `onnxruntime`, que hoy llega a través de él (§5.2).
- `README.md` dice todavía "Repo with several codes learning (larping) local AI".
- **Solución:** recrear el `.venv` (borrarlo y hacer `uv sync` con `CMAKE_ARGS` para llama-cpp-python) y cambiar `[project.scripts]`.

### 8.6 Rutas absolutas en el código

| Dónde | Ruta |
|---|---|
| `.env:4-6`, `:9`, `:12-13` | `/home/david/models/...`, `/home/david/codes/Aigis/src/aigis/assets/...` |
| `prueba.py:7` | `/home/david/models/gemma-4-12b-it-Q5_K_M.gguf` |
| `pruebaTURNS.py:22` | `/home/david/models/Namo-Turn-Detector-v1-Multilingual.onnx`, y además `device=27` fijo en el `InputStream` |
| `pruebaVAD.py:12` | `/home/david/models/silero_vad.onnx` |
| `.venv/bin/*` | `/home/david/codes/AI-larping/.venv` (§8.5) |
| `.venv/lib/python3.12/site-packages/aigis.pth` | `/home/david/codes/Aigis/src` (normal en una instalación editable) |

`src/aigis/` no contiene rutas absolutas: todo lo lee del `.env`, salvo el id de Hugging Face de Namo. **Solución:** usar rutas relativas a un `MODELS_DIR` y resolver `assets/` con `Path(__file__).parent`.

### 8.7 (Nuevo) `chat_format="gemma"`: el system prompt se pierde y el formato no es el de Gemma 4

- **Causa:** `GemmaAdaptador.py:12` fija `chat_format="gemma"`. En llama-cpp-python, `format_gemma` registra un debug de que `role='system'` no está permitido y luego **llama a `_format_no_colon_single(system_message="", …)`**, así que el system prompt no llega al modelo. Además usa `<start_of_turn>`/`<end_of_turn>` (`.venv/…/llama_cpp/llama_chat_format.py:1438-1453`).
- El GGUF es **Gemma 4** y su plantilla embebida usa `<|turn>`/`<turn|>` y canales `<|channel>thought…<channel|>` (metadatos `tokenizer.chat_template` del GGUF, vistos con `verbose=True`).
- **Síntoma:** Aigis no recibe la personalidad ni las reglas de "no Markdown". En la prueba, la respuesta empezaba por `<|channel>thought\n<channel|>`, y `limpiar_texto` no lo elimina, así que llegaría al TTS.
- **Solución:** quitar `chat_format`. Si no se pasa y el GGUF trae `tokenizer.chat_template`, llama-cpp-python usa `chat_template.default` (`llama_cpp/llama.py:539-561`). Que con la plantilla embebida desaparezcan los tokens de canal en la salida está **sin verificar**. Filtrar además los tokens `<|…|>` en `limpiar_texto`.
- **Estado:** ✅ confirmado leyendo el código de la librería instalada y en una ejecución real.

### 8.8 (Nuevo) Contexto del LLM: `n_ctx = max_tokens = 1000` e historial sin límite

- **Causa:** `GemmaAdaptador.py:11` (`n_ctx=max_tokens`) y `:36` (`max_tokens=self.max_tokens`), con un historial que nunca se recorta (`:31`, `:46`).
- **Síntoma esperado:** tras unos pocos turnos, llama-cpp-python lanza `ValueError("Requested tokens (…) exceed context window of …")` (`llama_cpp/llama.py:1345-1348`). Nadie lo captura en `main.py`, así que el proceso muere (R6). Que el streaming lance la excepción exactamente al iterar el generador está **sin verificar** en ejecución.
- **Solución:** separar `LLM_N_CTX` (por ejemplo 8192) de `LLM_MAX_TOKENS` (por ejemplo 256), recortar el historial manteniendo el system prompt y envolver la llamada en `try`.

### 8.9 (Nuevo) Otros fallos detectados leyendo el código

| Problema | Dónde | Propuesta |
|---|---|---|
| Sin `timeout` en las peticiones HTTP: si el servidor se cuelga, el sintetizador se bloquea para siempre (y `aigis_hablando` puede quedar mal) | `QwenTtsAdaptador.py:28`, `:44` | `timeout=(2, 30)` y reintento |
| Si el servidor está caído al arrancar, el constructor lanza una excepción sin capturar | `QwenTtsAdaptador.py:28` | Comprobar `/health` y ofrecer un modo solo texto (TODO de §10) |
| La voz no se vuelve a registrar si se reinicia el servidor | `QwenTtsAdaptador.py:20-32` | Si hay error 400 `unknown voice`, registrar de nuevo y reintentar |
| El filtro de alucinaciones descarta frases legítimas ("gracias.") | `WhisperOnnxAdaptador.py:33-37` | Comparar con la frase entera o usar una regex anclada |
| Anotación `-> bool` incorrecta | `NamoAdaptador.py:13` | `-> dict` / `TypedDict` |
| `FRECUENCIA`, `CHUNK_SIZE` y `CANALES` no se pasan al micrófono | `main.py:48` | `MicrofonoLocalAdaptador(FRECUENCIA, CHUNK_SIZE, CANALES)` |
| `status` del callback ignorado (overflows) | `MicrofonoLocalAdaptador.py:14-17` | Registrar los avisos |
| Silero sin las 64 muestras de contexto | `SileroVadAdaptador.py:16-22` | Replicar `OnnxWrapper` |
| La "frase a medias" no caduca | `main.py:182-184` | Timeout que fuerce el turno completo |
| Variables `PYTORCH_*`/`MIOPEN_*` y el `warnings.filterwarnings` son restos sin efecto | `main.py:2-5`, `:13` | Eliminar |
| `verbose=False` oculta el diagnóstico de llama.cpp | `GemmaAdaptador.py:13` | Hacerlo configurable |
| Solo 18 de 48 capas en GPU y `n_threads=4` | `GemmaAdaptador.py:10`, `:14` | Medir con `n_gpu_layers=-1` (VRAM compartida con el TTS: **sin verificar**) |
| El índice de PyTorch no es explícito y arrastra `requests` 2.28.1 y `numpy` | `pyproject.toml:24-25`, `uv.lock:830`, `:1554` | `explicit = true` y `[tool.uv.sources]` |

---

## 9. Archivos sueltos de la raíz

| Archivo | Qué es | Estado en git |
|---|---|---|
| `prueba.py` | Primer prototipo (commit `6b79676`, "first try, just llm model"): chat por terminal con Gemma (`n_gpu_layers=-1`, `n_ctx=8000`, `chat_format="gemma"`, el mismo problema de §8.7) que va guardando la conversación en `historial_conversacion.md` (`prueba.py:21` abre el archivo en modo append). | Versionado |
| `pruebaTURNS.py` | Prueba del detector de turno (commit `9737add`): captura audio del dispositivo `27`, fijo en el código, y se lo pasa a un `AutoProcessor` de Namo y al ONNX como si fuera un modelo de audio. Namo trabaja sobre texto, así que probablemente es un experimento fallido (**sin verificar**: no se ha ejecutado). | Versionado |
| `pruebaVAD.py` | Prueba de Silero VAD v5 con micrófono (commit `e0e3372`). Es el antecedente directo de `SileroVadAdaptador`. | Versionado |
| `historial_conversacion.md` | Log de conversaciones que escribe `prueba.py`. Ahora está **vacío (0 bytes)**. | Ignorado (`.gitignore:1`) |
| `modelos/` | 6.6 GB de checkpoints de Hugging Face de Qwen3-TTS para la librería Python `qwen-tts`: `qwen-tts-base` (1.7B, `tts_model_size: "1b7"`) y `qwen-tts-base-0.6B` (`"0b6"`). El código actual **no los usa**: el TTS va con los GGUF de `~/models/qwentts/`. | Ignorado (`.gitignore:6`) |
| `__pycache__/` (raíz) | `.pyc` antiguos de los adaptadores, de cuando estaban en la raíz. Basura. | Ignorado (`*.pyc`) |
| `src/aigis/scripts/listar_micros.py` | Lista los dispositivos de entrada de `sounddevice` con su ID (`:5-8`). Sirve para elegir el micrófono, aunque hoy el adaptador no admite elegir dispositivo. | Versionado |
| `TODOs.txt` | Lista de pendientes (§10). | Ignorado (`.gitignore:9`), no está en git |
| `src/__init__.py` | Vacío y sobrante: `src/` no es un paquete. | Versionado |

---

## 10. Pendientes

### 10.1 Contenido de `TODOs.txt`

> Hay que hacer una version de esto estable:
> - Hacerle un directorio especifico para los modelos
> - Conectarlo adecuadamente con el servidor de qwentts.cpp
> - Automatizar el uso con un comando, que levante el servidor de voz y active los scripts
> - Hacer que la voz sea opcional y solo se intente usar cuando el servidor de voz esté activo (para tener un modo solo texto)
> - Dockerizar esto en algun momento xd

### 10.2 Siguientes pasos priorizados

**P0: que funcione**

1. Fijar `os.environ["ROCBLAS_TENSILE_LIBPATH"] = "/opt/rocm/lib/rocblas/library"` en `main.py` antes de `import llama_cpp` (§8.2, verificado). Quitar `torch.cuda.set_device` e `import torch` de `main.py` (R5).
2. Quitar `chat_format="gemma"` en `GemmaAdaptador` (§8.7) y separar `n_ctx` de `max_tokens`, recortando el historial (§8.8).
3. Commitear `pyproject.toml` + `uv.lock` del working tree (§8.1) y declarar `onnxruntime`, `transformers`, `numpy` y `requests`.

**P1: robustez**

4. Cambiar a torch CPU con índice `explicit = true` y quitar `qwen-tts`, `torchaudio` y `torchvision` (§8.2/8.3). Así sobran el truco del orden de imports y `ROCBLAS_TENSILE_LIBPATH`.
5. Adaptador TTS: `timeout`, comprobación de `/health`, nuevo registro de la voz ante `unknown voice` y modo solo texto si el servidor no está (TODO).
6. `try/except` alrededor de cada turno en `main.py`, y apagado limpio (vaciar colas, `sd.stop()`, cerrar el stream).
7. Arreglar la sincronización de `aigis_hablando`: un contador de frases pendientes o un `threading.Event` que se active al encolar la primera frase y se desactive cuando el reproductor consuma la última (R1–R3).
8. Arreglar el filtro de alucinaciones de Whisper y añadir un timeout a `contexto_parcial`.

**P2: higiene y mantenimiento**

9. Recrear `.venv` (restos de "AI-larping") y cambiar `[project.scripts]` a `aigis = "aigis.main:main"` con imports `aigis.adapters.*` (§7.1, §8.5).
10. Un solo `MODELS_DIR` en el `.env`, más un `.env.example`. Leer las variables del `.env` que se ignoran (§4).
11. Un script o `justfile` que arranque `tts-server` en 8081, espere a `/health` y lance Aigis (TODO).
12. Contexto de 64 muestras en Silero y pre-roll de audio.
13. Medir `n_gpu_layers=-1` y `n_threads` frente a la VRAM que usa el servidor TTS, y fijar con `GGML_VK_VISIBLE_DEVICES` qué GPU usa Vulkan (**sin verificar**).
14. Limpiar la raíz: mover `prueba*.py` a `experiments/`, borrar `__pycache__/` y `src/__init__.py`, y decidir qué hacer con `modelos/` (6.6 GB sin uso).
15. Dockerizar (TODO). Hará falta pasar `/dev/kfd`, `/dev/dri` y el audio, lo que no es trivial.

---

## Historia del proyecto (git)

| Commit | Fecha | Qué |
|---|---|---|
| `3e298dd` | 2026-07-25 | first commit (README) |
| `6b79676` | 2026-08-20 | Prototipo solo LLM (`prueba.py`, paquete `ai_larping`) |
| `9737add` / `e0e3372` | 2026-08-20 | Pruebas de detector de turno y VAD; primer `pyproject.toml` |
| `3999de4` | 2026-08-20 | `prueba-full.py` ("hardcoded paths all over my code") |
| `729d6df` | 2026-08-20 | Refactor a adaptadores; `ai_larping` → `Aigis`; VAD + STT funcionando |
| `ae6ed21` | 2026-08-21 | Añade `GemmaAdaptador` ("aigis is now answering!") |
| `d99bc34` | 2026-08-23 | `Aigis` → `aigis`; `QwenTtsAdaptador` vía servidor C++; latentes `.spk`/`.rvq`; doble cola ("partially working, still has LOTS of issues") |
| `251bb2f`, `120f107`, `7dc1c91` | 2026-08-24 → 11-10 | `.gitignore`, README |
| `253edc3` | 2026-12-17 | Configuración de skills de agentes (`CLAUDE.md`, `docs/agents/`) |
| *working tree* | — | Dependencias declaradas en pyproject/lock e `import llama_cpp` primero en `main.py` (sin commitear) |

---

## Fuentes

**Repositorio y entorno local** (comandos de solo lectura): código de `src/aigis/`, `git log`, `git diff`, `pyproject.toml`, `uv.lock`, `uv pip list`, `uv lock --check --offline`, `uv sync --dry-run`, `readelf`, `ldd`, `nm`, `LD_DEBUG=bindings`, `rocminfo`, `ss -ltnp`, `docker ps`, `~/qwentts.cpp` (README, `tools/tts-server.cpp`, `src/tts-server.h`, `--help`, `build/CMakeCache.txt`), código instalado de `llama_cpp`, `dotenv` y `sounddevice` en `.venv`.

**URLs consultadas:**

- https://github.com/abetlen/llama-cpp-python/blob/main/README.md: build con HIP (`CMAKE_ARGS="-DGGML_HIP=on"`), wheels ROCm y reinstalación.
- https://docs.astral.sh/uv/concepts/projects/sync/: `uv sync` exacto y `uv run` inexacto.
- https://docs.astral.sh/uv/guides/integration/pytorch/: índices de PyTorch en uv, `explicit = true` y URL `rocm7.2`.
- https://download.pytorch.org/whl/rocm7.2/torch/: existe `torch-2.14.1+rocm7.2` cp312.
- https://download.pytorch.org/whl/rocm7.2/torchaudio/ y https://download.pytorch.org/whl/rocm7.2/torchvision/: últimas versiones disponibles.
- https://download.pytorch.org/whl/cpu/torch/: existe `torch-2.14.1+cpu` cp312.
- https://raw.githubusercontent.com/ROCm/rocBLAS/develop/library/src/tensile_host.cpp: búsqueda de la ruta Tensile (`dl_iterate_phdr`, `"rocblas."`, `ROCBLAS_TENSILE_LIBPATH`).
- https://github.com/snakers4/silero-vad: sample rates soportados.
- https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/utils_vad.py: 512 muestras a 16 kHz, estado `(2,B,128)` y contexto de 64 muestras.
- https://python-sounddevice.readthedocs.io/en/latest/api/convenience-functions.html: `play`/`wait`, dtypes admitidos y reproducciones solapadas.
- https://github.com/ServeurpersoCom/qwentts.cpp: origen del servidor TTS (se leyó la copia local en `~/qwentts.cpp`).
