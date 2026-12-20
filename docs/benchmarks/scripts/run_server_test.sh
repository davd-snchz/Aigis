#!/usr/bin/env bash
# uso: run_server_test.sh <modelo.gguf> <etiqueta>
M=$1; L=$2; base=$(~/bench/vram.sh)
~/llama.cpp/build/bin/llama-server -m ~/models/$M -dev Vulkan0 -ngl 99 -c 8192 -fa on --jinja \
  --reasoning off --reasoning-budget 0 --reasoning-format deepseek --port 8099 --host 127.0.0.1 >server_$L.log 2>&1 & pid=$!
until curl -sf localhost:8099/health >/dev/null; do sleep 1; kill -0 $pid 2>/dev/null || { echo "server muerto"; tail -5 server_$L.log; exit 1; }; done
loaded=$(~/bench/vram.sh)
python3 tools_test.py $L > tools_$L.jsonl; for k in 2 3 4; do python3 tools_test.py $L > tools_${L}_r$k.jsonl; done
peak=$(~/bench/vram.sh)
kill $pid; wait $pid 2>/dev/null
echo "{\"modelo\":\"$L\",\"vram_base_mib\":$base,\"vram_cargado_mib\":$((loaded-base)),\"vram_tras_prueba_mib\":$((peak-base))}"
tail -1 tools_$L.jsonl
