import json, os, sys, time, torch, scipy.io.wavfile as wf
from pocket_tts import TTSModel
sys.path.insert(0, os.path.expanduser("~/bench/tts"))
FRASES = [
 "Hola, ¿qué tal? Dime en qué te puedo ayudar.",
 "Vale, le pido al agente que revise los issues abiertos y te aviso cuando termine.",
 "Doce por siete son ochenta y cuatro.",
 "Ya está: el agente ha revisado el repositorio y hay tres issues abiertos, uno de ellos urgente. Te dejo el detalle en la app.",
 "Mañana en Valencia hará sol por la mañana y algo de viento por la tarde, con unos diecinueve grados.",
]
torch.set_num_threads(int(sys.argv[1]) if len(sys.argv) > 1 else 4)
m = TTSModel.load_model(language="spanish"); os.makedirs("out", exist_ok=True); res = []
for voz in ["lola", "rafael"]:
    st = m.get_state_for_audio_prompt(voz)
    list(m.generate_audio_stream(st, "Calentando."))
    for i, f in enumerate(FRASES):
        t0 = time.perf_counter(); ttfa = None; chunks = []
        for c in m.generate_audio_stream(st, f):
            if ttfa is None: ttfa = time.perf_counter() - t0
            chunks.append(c)
        tot = time.perf_counter() - t0; a = torch.cat(chunks); dur = a.shape[-1] / m.sample_rate
        wf.write(f"out/{voz}_{i}.wav", m.sample_rate, a.numpy())
        res.append({"voz": voz, "frase": i, "ttfa_s": round(ttfa, 3), "rtf": round(tot / dur, 3)}); print(json.dumps(res[-1]), flush=True)
n = len(res)
print(json.dumps({"modelo": f"pocket-cpu-{torch.get_num_threads()}hilos", "ttfa_medio_s": round(sum(r["ttfa_s"] for r in res)/n, 3),
                  "ttfa_max_s": max(r["ttfa_s"] for r in res), "rtf_medio": round(sum(r["rtf"] for r in res)/n, 3)}))
