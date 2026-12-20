"""PROTOTIPO desechable (ticket «Diseñar la voz de la Persona con VoiceDesign»). No es código de producción.

Uso: python disenar_voz.py <qwentts.cpp/build> <talker-voicedesign.gguf> <talker-0.6b-base.gguf> <codec.gguf> <salida/>

1. Diseña VARIANTES con Qwen3-TTS 1.7B VoiceDesign: cada una dice REF_TEXT y su WAV pasa a ser la referencia.
2. Clona cada referencia con Qwen3-TTS 0.6B Base (--lang spanish) y le hace decir FRASES.
3. Escribe salida/escuchar.html para comparar de oído la referencia diseñada y su clon.
"""
import html, subprocess, sys, wave
from pathlib import Path

BUILD, DESIGN, BASE, CODEC, OUT = sys.argv[1:6]
OUT = Path(OUT)
OUT.mkdir(parents=True, exist_ok=True)

DESC_ES = ("Mujer de 25 a 35 años, española peninsular, con acento de España (castellano). Registro medio, "
           "voz cálida y serena, ritmo pausado, natural y conversacional, sin tono de locutora.")
DESC_EN = ("Female, 25 to 35 years old, native speaker of Spanish from Spain, Castilian peninsular accent. "
           "Medium pitch, warm and calm voice, slow unhurried pace, natural and conversational, not a radio announcer.")
VARIANTES = [  # (nombre, instrucción, semilla)
    ("A", DESC_ES, 11), ("B", DESC_ES, 22), ("C", DESC_EN, 11), ("D", DESC_EN, 22),
]
# Referencia de ~10 s con marcas del acento peninsular: distinción c/z frente a s, «vosotros», j fuerte.
REF_TEXT = ("Buenas tardes. Os cuento: he revisado los cinco mensajes y la reunión de las doce y cuarto "
            "se ha movido al jueves. Si queréis, os lo dejo apuntado en la agenda.")
FRASES = [
    "Hola, ¿qué tal? Dime en qué te puedo ayudar.",
    "Vale, le pido al agente que revise los issues abiertos y te aviso cuando termine.",
    "Doce por siete son ochenta y cuatro.",
    "Ya está: el agente ha revisado el repositorio y hay tres issues abiertos, uno de ellos urgente. Te dejo el detalle en la app.",
    "Mañana en Valencia hará sol por la mañana y algo de viento por la tarde, con unos diecinueve grados.",
]
TTS = f"{BUILD}/qwen-tts"


def tts(texto, salida, *extra):
    subprocess.run([TTS, "--codec", CODEC, "--lang", "spanish", "-o", str(salida), *extra],
                   input=texto.encode(), check=True, capture_output=True)


def unir(wavs, salida, silencio_s=0.6):
    with wave.open(str(salida), "wb") as w:
        for i, p in enumerate(wavs):
            with wave.open(str(p)) as r:
                if i == 0:
                    w.setparams(r.getparams())
                else:
                    w.writeframes(b"\0\0" * int(r.getframerate() * silencio_s))
                w.writeframes(r.readframes(r.getnframes()))


(OUT / "ref.txt").write_text(REF_TEXT + "\n")
filas = []
for nombre, instr, semilla in VARIANTES:
    ref = OUT / f"{nombre}_referencia.wav"
    tts(REF_TEXT, ref, "--model", DESIGN, "--instruct", instr, "--seed", str(semilla))
    print(f"[{nombre}] referencia diseñada -> {ref.name}", flush=True)
    partes = []
    for i, f in enumerate(FRASES):
        p = OUT / f"{nombre}_clon_{i}.wav"
        tts(f, p, "--model", BASE, "--ref-wav", str(ref), "--ref-text", str(OUT / "ref.txt"), "--seed", "42")
        partes.append(p)
    unir(partes, OUT / f"{nombre}_clon.wav")
    for p in partes:
        p.unlink()
    print(f"[{nombre}] clon 0.6B -> {nombre}_clon.wav", flush=True)
    idioma = "ES" if instr is DESC_ES else "EN"
    filas.append(f"<tr><th>{nombre}</th><td>{idioma}, semilla {semilla}</td>"
                 f"<td><audio controls src='{nombre}_referencia.wav'></audio></td>"
                 f"<td><audio controls src='{nombre}_clon.wav'></audio></td></tr>")

(OUT / "escuchar.html").write_text(f"""<!doctype html><meta charset=utf-8><title>PROTOTIPO: voz de la Persona</title>
<style>body{{font:16px system-ui;margin:2rem;max-width:60rem}}td,th{{padding:.5rem;text-align:left}}</style>
<h1>Voz de la Persona (prototipo)</h1>
<p><b>Descripción ES:</b> {html.escape(DESC_ES)}<br><b>Descripción EN:</b> {html.escape(DESC_EN)}</p>
<p><b>Referencia:</b> {html.escape(REF_TEXT)}</p>
<p>Por cada variante: ¿suena de España? ¿Natural (1–5)? ¿Encaja con la Persona (serena, cálida, sin tono de locutora)?</p>
<table><tr><th></th><th>Instrucción</th><th>Referencia diseñada (1.7B VoiceDesign)</th><th>Clon (0.6B Base)</th></tr>
{''.join(filas)}</table>
""")
print(f"Abre {OUT / 'escuchar.html'}")
