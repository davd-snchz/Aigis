#!/usr/bin/env bash
# VRAM usada en la GPU 0 (dGPU), en MiB
rocm-smi -d 0 --showmeminfo vram --json | python3 -c "import sys,json;d=json.load(sys.stdin);print(int(d['card0']['VRAM Total Used Memory (B)'])//2**20)"
