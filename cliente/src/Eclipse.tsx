import { useEffect, useRef } from "react";

import type { Medidor } from "./medidor";
import type { Visual } from "./asistente";

const CENTRO = 200;
const SOL = 110;
const BORDE = 12;
const RAYOS = 48;
const RADIO_RAYOS = 126;

/**
 * Borde rojo como media luna rellena: grosor `w` en el centro y en punta en los
 * extremos, sobre la circunferencia del sol (radio `R`), en el mismo arco que la
 * marca (±113,6°).
 */
function mediaLuna(cx: number, cy: number, R: number, w: number): string {
  const Ro = R + w / 2;
  const ex = cx - 0.4 * Ro; // cos 113,6° ≈ −0,4
  const ey = 0.92 * Ro; //     sen 113,6° ≈ 0,92
  const flecha = ex - (cx - Ro + w);
  const ri = (ey * ey + flecha * flecha) / (2 * flecha);
  return `M ${ex} ${cy - ey} A ${Ro} ${Ro} 0 0 0 ${ex} ${cy + ey} A ${ri} ${ri} 0 0 1 ${ex} ${cy - ey} Z`;
}

const ANGULOS = Array.from({ length: RAYOS }, (_, i) => (i / RAYOS) * Math.PI * 2);

/** El eclipse del escenario: un estado visual para cada estado del asistente. */
export function Eclipse({ visual, medidor }: { visual: Visual; medidor: Medidor }) {
  const sol = useRef<SVGCircleElement>(null);
  const borde = useRef<SVGPathElement>(null);
  const rayos = useRef<SVGGElement>(null);
  const visualRef = useRef(visual);
  visualRef.current = visual;

  // La amplitud se dibuja fuera de React, a cada fotograma.
  useEffect(() => {
    let fotograma = 0;
    const dibujar = (t: number) => {
      const v = visualRef.current;
      const micro = v === "escuchando" ? medidor.nivel("micro") : 0;
      const habla = v === "hablando" || v === "interrupcion_falsa";
      const voz = habla ? medidor.nivel("voz") : 0;
      sol.current?.setAttribute("r", String(SOL + micro * 14));
      borde.current?.setAttribute("d", mediaLuna(CENTRO, CENTRO, SOL, habla ? 10 + voz * 14 : BORDE));
      rayos.current?.querySelectorAll("line").forEach((linea, i) => {
        const a = ANGULOS[i];
        const largo = habla ? 4 + voz * 30 * (0.4 + 0.6 * Math.abs(Math.sin(t / 140 + i * 1.7))) : 0;
        linea.setAttribute("x2", String(CENTRO + Math.cos(a) * (RADIO_RAYOS + largo)));
        linea.setAttribute("y2", String(CENTRO + Math.sin(a) * (RADIO_RAYOS + largo)));
      });
      fotograma = requestAnimationFrame(dibujar);
    };
    fotograma = requestAnimationFrame(dibujar);
    return () => cancelAnimationFrame(fotograma);
  }, [medidor]);

  return (
    <svg className={`eclipse ${visual}`} viewBox="0 0 400 400" aria-hidden="true">
      <circle className="orbita" cx={CENTRO} cy={CENTRO} r={182} />
      <g className="rayos" ref={rayos}>
        {ANGULOS.map((a) => {
          const x = CENTRO + Math.cos(a) * RADIO_RAYOS;
          const y = CENTRO + Math.sin(a) * RADIO_RAYOS;
          return <line key={a} x1={x} y1={y} x2={x} y2={y} />;
        })}
      </g>
      <circle className="sol" ref={sol} cx={CENTRO} cy={CENTRO} r={SOL} />
      <g className="giro">
        <path className="borde" ref={borde} d={mediaLuna(CENTRO, CENTRO, SOL, BORDE)} />
        <circle className="luna" cx={233} cy={CENTRO} r={104} />
      </g>
    </svg>
  );
}
