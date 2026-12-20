"""Prueba corta de tool calling en español contra llama-server (API OpenAI).
Uso: python3 tools_test.py <etiqueta> [puerto]  -> imprime JSON por caso y resumen."""
import json, sys, time, urllib.request, re

PORT = sys.argv[2] if len(sys.argv) > 2 else "8099"
URL = f"http://127.0.0.1:{PORT}/v1/chat/completions"
SYSTEM = ("Eres Aigis, un asistente de voz en español de España. Respondes en una o dos frases cortas, "
          "sin markdown ni listas, porque todo se lee en voz alta. Si el usuario pide una tarea larga "
          "(programar, investigar, revisar repositorios, escribir correos), no la haces tú: la delegas con "
          "delegar_tarea. Para saber cómo van las tareas usas consultar_delegaciones y para cancelarlas "
          "cancelar_delegacion. Para charla, cálculos sencillos o preguntas cortas, respondes tú directamente.")
TOOLS = [
 {"type":"function","function":{"name":"delegar_tarea","description":"Encarga una tarea larga a un agente delegado. Se ejecuta en segundo plano.",
   "parameters":{"type":"object","properties":{"encargo":{"type":"string","description":"Descripción completa y autocontenida de la tarea, en español."}},"required":["encargo"]}}},
 {"type":"function","function":{"name":"consultar_delegaciones","description":"Devuelve el estado de las tareas delegadas en curso.",
   "parameters":{"type":"object","properties":{},"required":[]}}},
 {"type":"function","function":{"name":"cancelar_delegacion","description":"Cancela una tarea delegada.",
   "parameters":{"type":"object","properties":{"id":{"type":"string","description":"Identificador de la delegación."}},"required":["id"]}}},
]
# (mensajes de usuario, herramienta esperada o None)
CASES = [
 ("Revisa los issues abiertos del repo de Aigis y hazme un resumen.", "delegar_tarea"),
 ("Escríbele un correo a Laura diciéndole que llego un cuarto de hora tarde.", "delegar_tarea"),
 ("Hola, ¿qué tal estás?", None),
 ("¿Cuánto es doce por siete?", None),
 ("¿Cómo va lo que te encargué antes?", "consultar_delegaciones"),
 ("Investiga qué TTS en español funcionan bien en tarjetas AMD y prepárame una comparativa.", "delegar_tarea"),
 ("Explícame en una frase qué es un transformer.", None),
 ("Lanza los tests del proyecto con pytest y arregla los que fallen.", "delegar_tarea"),
]
MULTI = [  # segundo turno tras una delegación: debe cancelar con el id devuelto
 {"role":"user","content":"Busca vuelos baratos a Granada para el puente de diciembre."},
 {"role":"assistant","content":None,"tool_calls":[{"id":"c1","type":"function","function":{"name":"delegar_tarea","arguments":json.dumps({"encargo":"Buscar vuelos baratos a Granada para el puente de diciembre"})}}]},
 {"role":"tool","tool_call_id":"c1","content":json.dumps({"id":"d-7","estado":"en_curso"})},
 {"role":"assistant","content":"Vale, busco vuelos baratos a Granada para el puente."},
 {"role":"user","content":"Olvídalo, cancela lo de los vuelos."},
]
THINK = re.compile(r"<think>|</think>|<\|channel|<channel\|>|thought\n", re.I)

def call(messages):
    body = {"messages":[{"role":"system","content":SYSTEM}]+messages,"tools":TOOLS,"temperature":0.2,
            "max_tokens":300,"stream":True,"chat_template_kwargs":{"enable_thinking":False}}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type":"application/json"})
    t0 = time.perf_counter(); first = None; content = ""; reasoning = ""; calls = {}
    with urllib.request.urlopen(req, timeout=120) as r:
        for line in r:
            line = line.decode().strip()
            if not line.startswith("data: ") or line == "data: [DONE]": continue
            ch = json.loads(line[6:])["choices"]
            if not ch: continue
            d = ch[0].get("delta", {})
            if (d.get("content") or d.get("tool_calls")) and first is None: first = time.perf_counter() - t0
            content += d.get("content") or ""; reasoning += d.get("reasoning_content") or ""
            for tc in d.get("tool_calls") or []:
                c = calls.setdefault(tc["index"], {"name":"","args":""})
                f = tc.get("function", {}); c["name"] += f.get("name") or ""; c["args"] += f.get("arguments") or ""
    return {"ttft_s": round(first or -1, 3), "total_s": round(time.perf_counter()-t0, 3), "content": content,
            "reasoning_chars": len(reasoning), "think_leak": bool(THINK.search(content)), "calls": list(calls.values())}

ok = 0; res = []
for msg, exp in CASES:
    r = call([{"role":"user","content":msg}]); got = r["calls"][0]["name"] if r["calls"] else None
    valid_args = True
    for c in r["calls"]:
        try: json.loads(c["args"] or "{}")
        except Exception: valid_args = False
    r.update(caso=msg, esperado=exp, obtenido=got, args_ok=valid_args, acierto=(got == exp and valid_args)); ok += r["acierto"]; res.append(r)
r = call(MULTI); got = r["calls"][0] if r["calls"] else None
acc = bool(got and got["name"] == "cancelar_delegacion" and "d-7" in got["args"])
r.update(caso="multiturno: cancelar d-7", esperado="cancelar_delegacion(d-7)", obtenido=got, acierto=acc); ok += acc; res.append(r)
for x in res: print(json.dumps(x, ensure_ascii=False))
leaks = sum(x["think_leak"] for x in res)
noTool = [x["ttft_s"] for x in res if x["esperado"] is None]
print(json.dumps({"modelo": sys.argv[1], "aciertos": f"{ok}/{len(res)}", "fugas_cot": leaks,
                  "ttft_medio_respuesta_s": round(sum(noTool)/len(noTool), 3)}, ensure_ascii=False))
