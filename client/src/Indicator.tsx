import { useEffect, useRef } from "react";

import type { Visual } from "./assistant";
import type { Delegation } from "./delegations";
import type { Meter } from "./meter";
import { Satellite } from "./Satellite";

const CENTER = 200;
const SUN = 110;
const RIM = 12;
const RAYS = 48;
const RAYS_RADIUS = 126;

/**
 * The red rim as a filled crescent: thickness `w` in the middle and pointed at the
 * ends, on the sun's circumference (radius `R`), on the same arc as the brand mark
 * (±113.6°).
 */
export function crescent(cx: number, cy: number, R: number, w: number): string {
  const Ro = R + w / 2;
  const ex = cx - 0.4 * Ro; // cos 113.6° ≈ −0.4
  const ey = 0.92 * Ro; //     sin 113.6° ≈ 0.92
  const sagitta = ex - (cx - Ro + w);
  const ri = (ey * ey + sagitta * sagitta) / (2 * sagitta);
  return `M ${ex} ${cy - ey} A ${Ro} ${Ro} 0 0 0 ${ex} ${cy + ey} A ${ri} ${ri} 0 0 1 ${ex} ${cy - ey} Z`;
}

const ORBIT = 182;
const SATELLITE_RADIUS = 20;
/** So many small eclipses fit on the orbit; the oldest make room. */
const FINISHED_IN_VIEW = 8;

const onTheOrbit = (angle: number) => ({
  x: CENTER + Math.cos(angle) * ORBIT,
  y: CENTER + Math.sin(angle) * ORBIT,
});

const ANGLES = Array.from({ length: RAYS }, (_, i) => (i / RAYS) * Math.PI * 2);

/**
 * The stage's indicator, drawn as an eclipse: one visual state for each state of
 * the assistant.
 */
export function Indicator({
  visual,
  meter,
  delegations = [],
}: {
  visual: Visual;
  meter: Meter;
  /** From the newest to the oldest. */
  delegations?: Delegation[];
}) {
  const sun = useRef<SVGCircleElement>(null);
  const rim = useRef<SVGPathElement>(null);
  const rays = useRef<SVGGElement>(null);
  const visualRef = useRef(visual);
  visualRef.current = visual;

  // The amplitude is drawn outside React, on every frame.
  useEffect(() => {
    let frame = 0;
    const draw = (t: number) => {
      const v = visualRef.current;
      const mic = v === "listening" ? meter.level("mic") : 0;
      const speaks = v === "speaking" || v === "false_interruption";
      const voice = speaks ? meter.level("voice") : 0;
      sun.current?.setAttribute("r", String(SUN + mic * 14));
      rim.current?.setAttribute("d", crescent(CENTER, CENTER, SUN, speaks ? 10 + voice * 14 : RIM));
      rays.current?.querySelectorAll("line").forEach((line, i) => {
        const a = ANGLES[i];
        const length = speaks ? 4 + voice * 30 * (0.4 + 0.6 * Math.abs(Math.sin(t / 140 + i * 1.7))) : 0;
        line.setAttribute("x2", String(CENTER + Math.cos(a) * (RAYS_RADIUS + length)));
        line.setAttribute("y2", String(CENTER + Math.sin(a) * (RAYS_RADIUS + length)));
      });
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [meter]);

  return (
    <svg className={`indicator ${visual}`} viewBox="0 0 400 400" aria-hidden="true">
      <circle className="orbit" cx={CENTER} cy={CENTER} r={ORBIT} />
      <Satellites delegations={delegations} />
      <g className="rays" ref={rays}>
        {ANGLES.map((a) => {
          const x = CENTER + Math.cos(a) * RAYS_RADIUS;
          const y = CENTER + Math.sin(a) * RAYS_RADIUS;
          return <line key={a} x1={x} y1={y} x2={x} y2={y} />;
        })}
      </g>
      <circle className="sun" ref={sun} cx={CENTER} cy={CENTER} r={SUN} />
      <g className="spin">
        <path className="rim" ref={rim} d={crescent(CENTER, CENTER, SUN, RIM)} />
        <circle className="moon" cx={233} cy={CENTER} r={104} />
      </g>
    </svg>
  );
}

/**
 * The Delegations around the indicator: those in progress orbit; finished ones stay
 * still at the top as small eclipses, the newest highest.
 */
function Satellites({ delegations }: { delegations: Delegation[] }) {
  const inProgress = delegations.filter((d) => d.state === "in_progress").reverse();
  const finished = delegations.filter((d) => d.state !== "in_progress").slice(0, FINISHED_IN_VIEW);
  return (
    <g className="satellites">
      <g className="orbiting">
        {inProgress.map((d, i) => {
          const { x, y } = onTheOrbit(Math.PI / 2 + (i * 2 * Math.PI) / Math.max(inProgress.length, 3));
          return <Satellite key={`${d.boot}:${d.id}`} delegation={d} x={x} y={y} r={SATELLITE_RADIUS} />;
        })}
      </g>
      {finished.map((d, i) => {
        const { x, y } = onTheOrbit(-Math.PI / 2 - i * 0.42);
        return <Satellite key={`${d.boot}:${d.id}`} delegation={d} x={x} y={y} r={SATELLITE_RADIUS} />;
      })}
    </g>
  );
}
