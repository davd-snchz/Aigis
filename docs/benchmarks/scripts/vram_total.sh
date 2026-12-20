#!/usr/bin/env bash
# uso: vram_total.sh <talker.gguf> <etiqueta>: LLM (Gemma 4 12B QAT, 8k) + Parakeet v3 (Vulkan) + Qwen3-TTS, a la vez
H=$HOME; base=$($H/bench/vram.sh)
$H/llama.cpp/build/bin/llama-server -m $H/models/gemma-4-12b-it-qat-q4_0.gguf -dev Vulkan0 -ngl 99 -c 8192 -fa on --jinja --reasoning off --reasoning-budget 0 --reasoning-format deepseek --port 8099 >/dev/null 2>&1 & p1=$!
PARAKEET_DEVICE=Vulkan0 $H/bench/parakeet.cpp/build/examples/server/parakeet-server --model $H/models/tdt-0.6b-v3-q8_0.gguf --port 8097 >/dev/null 2>&1 & p2=$!
$H/qwentts.cpp/build/tts-server --model $1 --codec $H/models/qwentts/qwen-tokenizer-12hz-Q8_0.gguf --lang spanish --port 8098 >/dev/null 2>&1 & p3=$!
until curl -sf localhost:8099/health >/dev/null && curl -s localhost:8097/health >/dev/null && curl -sf localhost:8098/v1/models >/dev/null; do sleep 1; done
python3 -c "import base64,json,urllib.request;d='$H/bench/tts/cv/spk_1a3e5f09';urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8098/v1/audio/voices',json.dumps({'name':'v','ref_text':open(d+'/ref.txt').read(),'wav_b64':base64.b64encode(open(d+'/ref.wav','rb').read()).decode()}).encode(),{'Content-Type':'application/json'})).read()"
loaded=$(( $($H/bench/vram.sh) - base )); peak=$loaded
( for i in 1 2 3; do
   curl -s localhost:8097/v1/audio/transcriptions -F file=@$H/bench/stt/cv/05.wav -F model=p >/dev/null &
   curl -s localhost:8099/v1/chat/completions -H 'Content-Type: application/json' -d '{"messages":[{"role":"user","content":"Cuéntame en tres frases la historia de Granada."}],"max_tokens":200}' >/dev/null &
   curl -s localhost:8098/v1/audio/speech -H 'Content-Type: application/json' -d '{"input":"Mañana en Valencia hará sol por la mañana y algo de viento por la tarde, con unos diecinueve grados.","voice":"v","response_format":"pcm"}' -o /tmp/claude-1000/s/336045418576/scratchpad/tts_$i.pcm &
   wait; done ) & load=$!
while kill -0 $load 2>/dev/null; do v=$(( $($H/bench/vram.sh) - base )); [ $v -gt $peak ] && peak=$v; sleep 0.2; done
kill $p1 $p2 $p3; wait 2>/dev/null
echo "{\"combo\":\"$2\",\"vram_base_escritorio_mib\":$base,\"vram_cargado_mib\":$loaded,\"vram_pico_mib\":$peak}"
