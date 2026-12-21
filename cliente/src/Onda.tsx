import { useEffect, useRef } from "react";

import type { Medidor } from "./medidor";
import type { Visual } from "./asistente";

/** La onda bajo el indicador: la voz del usuario al escuchar y la del asistente al hablar. */
export function Onda({ visual, medidor }: { visual: Visual; medidor: Medidor }) {
  const lienzo = useRef<HTMLCanvasElement>(null);
  const visualRef = useRef(visual);
  visualRef.current = visual;

  useEffect(() => {
    let fotograma = 0;
    const dibujar = (t: number) => {
      const c = lienzo.current;
      const g = c?.getContext("2d");
      if (c && g) {
        const v = visualRef.current;
        const nivel = v === "escuchando" ? medidor.nivel("micro") : v === "hablando" || v === "interrupcion_falsa" ? medidor.nivel("voz") : 0;
        const pensando = v === "pensando";
        const amplitud = nivel * 80 + (pensando ? 6 : 0);
        const medio = c.height / 2;
        g.clearRect(0, 0, c.width, c.height);
        g.strokeStyle = getComputedStyle(c).color;
        g.lineWidth = 2;
        g.beginPath();
        for (let x = 0; x <= c.width; x += 4) {
          const k = x / c.width;
          const envolvente = Math.sin(Math.PI * k);
          const y =
            medio +
            envolvente *
              amplitud *
              (Math.sin(x / 23 + t / 90) * 0.6 + Math.sin(x / 7.3 - t / 50) * 0.4) *
              (pensando ? Math.sin(t / 300 + k * 6) : 1);
          if (x) g.lineTo(x, y);
          else g.moveTo(x, y);
        }
        g.stroke();
      }
      fotograma = requestAnimationFrame(dibujar);
    };
    fotograma = requestAnimationFrame(dibujar);
    return () => cancelAnimationFrame(fotograma);
  }, [medidor]);

  return <canvas className="onda" ref={lienzo} width={1200} height={220} aria-hidden="true" />;
}
