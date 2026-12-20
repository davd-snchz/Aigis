#!/usr/bin/env bash
# Graba cada frase de frases.txt en wav/NN.wav (16 kHz mono). Enter para empezar, Enter para parar.
cd "$(dirname "$0")"; i=0
while IFS= read -r frase <&3; do
  i=$((i+1)); f=$(printf "wav/%02d.wav" "$i")
  [ -s "$f" ] && { echo "[$i] ya existe, salto"; continue; }
  echo; echo "[$i/30] $frase"
  read -rp "  Enter para grabar..." _
  pw-record --rate 16000 --channels 1 --format s16 "$f" & pid=$!
  read -rp "  ...grabando. Enter para parar." _
  kill -INT $pid; wait $pid 2>/dev/null
  read -rp "  [r] repetir, Enter seguir: " r
  [ "$r" = r ] && { rm -f "$f"; i=$((i-1)); exec 3<&-; exec "$0"; }
done 3< frases.txt
echo "Listo: $(ls wav | wc -l) archivos en $(pwd)/wav"
