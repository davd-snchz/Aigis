"""uso: stt_bench.py <motor: parakeet|whisper> <gpu|cpu> <dir con NN.wav y ref.tsv> [etiqueta]
Levanta el servidor con el modelo cargado, transcribe cada wav (una petición por frase, en caliente) y mide WER y latencia."""
import json, os, re, subprocess, sys, time, unicodedata, uuid, urllib.request, wave, glob
ENG, DEV, DIR = sys.argv[1], sys.argv[2], sys.argv[3]; LABEL = sys.argv[4] if len(sys.argv) > 4 else os.path.basename(DIR.rstrip('/'))
H = os.path.expanduser("~"); env = dict(os.environ); PORT = 8097
if ENG == "parakeet":
    cmd = [f"{H}/bench/parakeet.cpp/build/examples/server/parakeet-server", "--model", f"{H}/models/tdt-0.6b-v3-q8_0.gguf", "--port", str(PORT), "--threads", "8"]
    env["PARAKEET_DEVICE"] = "Vulkan0" if DEV == "gpu" else "cpu"; path = "/v1/audio/transcriptions"; health = "/health"
else:
    cmd = [f"{H}/bench/whisper.cpp/build/bin/whisper-server", "-m", f"{H}/models/ggml-large-v3-turbo.bin", "-l", "es", "--port", str(PORT), "-t", "8", "-nt"]
    cmd += ["-ng"] if DEV == "cpu" else ["-dev", "0"]; path = "/inference"; health = "/"
srv = subprocess.Popen(cmd, env=env, stdout=open(f"srv_{ENG}_{DEV}.log", "w"), stderr=subprocess.STDOUT)
for _ in range(600):
    try: urllib.request.urlopen(f"http://127.0.0.1:{PORT}{health}", timeout=1); break
    except urllib.error.HTTPError: break
    except Exception: time.sleep(0.5)
def transcribe(wav):
    b = uuid.uuid4().hex; data = open(wav, "rb").read()
    fields = {"model": "parakeet", "language": "es", "response_format": "json", "temperature": "0"}
    body = b"".join(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields.items())
    body += f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n".encode() + data + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", body, {"Content-Type": f"multipart/form-data; boundary={b}"})
    t0 = time.perf_counter(); r = json.load(urllib.request.urlopen(req, timeout=300)); return r.get("text", "").strip(), time.perf_counter() - t0
def norm(s):
    s = unicodedata.normalize("NFC", s.lower()); s = re.sub(r"[^\w\sáéíóúüñ]", " ", s); return s.split()
def edits(a, b):
    d = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        p, d[0] = d[0], i
        for j in range(1, len(b) + 1): p, d[j] = d[j], min(d[j] + 1, d[j-1] + 1, p + (a[i-1] != b[j-1]))
    return d[len(b)]
refs = dict(l.rstrip("\n").split("\t", 1) for l in open(f"{DIR}/ref.tsv"))
transcribe(f"{DIR}/{sorted(refs)[0]}.wav")  # calentamiento
E = N = 0; lat = []; rows = []
for k in sorted(refs):
    w = f"{DIR}/{k}.wav"; dur = wave.open(w).getnframes() / 16000
    hyp, t = transcribe(w); e = edits(norm(refs[k]), norm(hyp)); E += e; N += len(norm(refs[k])); lat.append(t)
    rows.append({"id": k, "audio_s": round(dur, 2), "lat_s": round(t, 3), "errores": e, "ref": refs[k], "hyp": hyp})
srv.terminate(); srv.wait()
os.makedirs("res", exist_ok=True)
with open(f"res/{LABEL}_{ENG}_{DEV}.jsonl", "w") as f:
    for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
lat.sort()
print(json.dumps({"set": LABEL, "motor": ENG, "dispositivo": DEV, "frases": len(rows), "WER_%": round(100 * E / N, 2),
                  "lat_media_s": round(sum(lat) / len(lat), 3), "lat_p90_s": round(lat[int(0.9 * (len(lat) - 1))], 3),
                  "audio_medio_s": round(sum(r["audio_s"] for r in rows) / len(rows), 2)}, ensure_ascii=False))
