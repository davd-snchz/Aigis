import { useEffect, useRef } from "react";

import type { Medidor } from "./medidor";
import type { Visual } from "./asistente";
import type { Delegacion } from "./delegaciones";
import { Satelite } from "./Satelite";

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
export function mediaLuna(cx: number, cy: number, R: number, w: number): string {
  const Ro = R + w / 2;
  const ex = cx - 0.4 * Ro; // cos 113,6° ≈ −0,4
  const ey = 0.92 * Ro; //     sen 113,6° ≈ 0,92
  const flecha = ex - (cx - Ro + w);
  const ri = (ey * ey + flecha * flecha) / (2 * flecha);
  return `M ${ex} ${cy - ey} A ${Ro} ${Ro} 0 0 0 ${ex} ${cy + ey} A ${ri} ${ri} 0 0 1 ${ex} ${cy - ey} Z`;
}

const ORBITA = 182;
const RADIO_SATELITE = 20;
/** En la órbita caben tantos eclipses pequeños; los más viejos dejan sitio. */
const TERMINADAS_A_LA_VISTA = 8;

const enLaOrbita = (angulo: number) => ({
  x: CENTRO + Math.cos(angulo) * ORBITA,
  y: CENTRO + Math.sin(angulo) * ORBITA,
});

const ANGULOS = Array.from({ length: RAYOS }, (_, i) => (i / RAYOS) * Math.PI * 2);

/**
 * El indicador del escenario, dibujado como un eclipse: un estado visual para cada
 * estado del asistente.
 */
export function Indicador({
  visual,
  medidor,
  delegaciones = [],
}: {
  visual: Visual;
  medidor: Medidor;
  /** De la más nueva a la más vieja. */
  delegaciones?: Delegacion[];
}) {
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
    <svg className={`indicador ${visual}`} viewBox="0 0 400 400" aria-hidden="true">
      <circle className="orbita" cx={CENTRO} cy={CENTRO} r={ORBITA} />
      <Satelites delegaciones={delegaciones} />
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

/**
 * Las Delegaciones alrededor del indicador: las en curso orbitan; las terminadas
 * se quedan quietas arriba como eclipses pequeños, la más nueva en lo alto.
 */
function Satelites({ delegaciones }: { delegaciones: Delegacion[] }) {
  const enCurso = delegaciones.filter((d) => d.estado === "en_curso").reverse();
  const terminadas = delegaciones.filter((d) => d.estado !== "en_curso").slice(0, TERMINADAS_A_LA_VISTA);
  return (
    <g className="satelites">
      <g className="orbitando">
        {enCurso.map((d, i) => {
          const { x, y } = enLaOrbita(Math.PI / 2 + (i * 2 * Math.PI) / Math.max(enCurso.length, 3));
          return <Satelite key={`${d.arranque}:${d.id}`} delegacion={d} x={x} y={y} r={RADIO_SATELITE} />;
        })}
      </g>
      {terminadas.map((d, i) => {
        const { x, y } = enLaOrbita(-Math.PI / 2 - i * 0.42);
        return <Satelite key={`${d.arranque}:${d.id}`} delegacion={d} x={x} y={y} r={RADIO_SATELITE} />;
      })}
    </g>
  );
}
