"""uso: qwen_bench.py <talker.gguf> <etiqueta>. Levanta tts-server (Vulkan, --lang spanish), registra las voces
de cv/spk_* elegidas, sintetiza FRASES en PCM streaming y mide TTFA, RTF y VRAM. Guarda out/<etiqueta>/<voz>_<n>.wav"""
import base64, json, os, subprocess, sys, threading, time, urllib.request, wave
TALKER, LABEL = sys.argv[1], sys.argv[2]
CODEC = os.path.expanduser("~/models/qwentts/qwen-tokenizer-12hz-Q8_0.gguf")
VOICES = ["spk_1a3e5f09", "spk_7cfd1fe6"]  # mujer Centro-Sur, hombre Norte peninsular
FRASES = [
 "Hola, ¿qué tal? Dime en qué te puedo ayudar.",
 "Vale, le pido al agente que revise los issues abiertos y te aviso cuando termine.",
 "Doce por siete son ochenta y cuatro.",
 "Ya está: el agente ha revisado el repositorio y hay tres issues abiertos, uno de ellos urgente. Te dejo el detalle en la app.",
 "Mañana en Valencia hará sol por la mañana y algo de viento por la tarde, con unos diecinueve grados.",
]
vram = lambda: int(subprocess.check_output([os.path.expanduser("~/bench/vram.sh")]).strip())
base = vram()
srv = subprocess.Popen([os.path.expanduser("~/qwentts.cpp/build/tts-server"), "--model", TALKER, "--codec", CODEC,
                        "--lang", "spanish", "--port", "8098"], stdout=open(f"server_{LABEL}.log","w"), stderr=subprocess.STDOUT)
def post(path, body, stream=False):
    req = urllib.request.Request("http://127.0.0.1:8098"+path, json.dumps(body).encode(), {"Content-Type":"application/json"})
    return urllib.request.urlopen(req, timeout=300)
for _ in range(240):
    try: urllib.request.urlopen("http://127.0.0.1:8098/v1/models", timeout=1); break
    except Exception: time.sleep(0.5)
loaded = vram() - base
peak = [loaded]; stop = False
def sampler():
    while not stop: peak[0] = max(peak[0], vram()-base); time.sleep(0.2)
threading.Thread(target=sampler, daemon=True).start()
for v in VOICES:
    d = f"cv/{v}"
    post("/v1/audio/voices", {"name": v, "ref_text": open(f"{d}/ref.txt").read().strip(),
                              "wav_b64": base64.b64encode(open(f"{d}/ref.wav","rb").read()).decode()}).read()
os.makedirs(f"out/{LABEL}", exist_ok=True); res = []
post("/v1/audio/speech", {"input": "Calentando.", "voice": VOICES[0], "response_format": "pcm"}).read()  # calentamiento
for v in VOICES:
    for i, f in enumerate(FRASES):
        t0 = time.perf_counter(); ttfa = None; pcm = b""
        with post("/v1/audio/speech", {"input": f, "voice": v, "response_format": "pcm", "seed": 42}) as r:
            while chunk := r.read(4096):
                if ttfa is None: ttfa = time.perf_counter() - t0
                pcm += chunk
        tot = time.perf_counter() - t0; dur = len(pcm)/2/24000
        with wave.open(f"out/{LABEL}/{v}_{i}.wav", "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(pcm)
        res.append({"voz": v, "frase": i, "ttfa_s": round(ttfa,3), "total_s": round(tot,3), "audio_s": round(dur,2), "rtf": round(tot/dur,3)})
        print(json.dumps(res[-1]), flush=True)
stop = True; srv.terminate(); srv.wait()
n = len(res)
print(json.dumps({"modelo": LABEL, "vram_cargado_mib": loaded, "vram_pico_mib": peak[0],
  "ttfa_medio_s": round(sum(r["ttfa_s"] for r in res)/n,3), "ttfa_max_s": max(r["ttfa_s"] for r in res),
  "rtf_medio": round(sum(r["rtf"] for r in res)/n,3)}))
