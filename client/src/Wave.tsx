import { useEffect, useRef } from "react";

import type { Visual } from "./assistant";
import type { Meter } from "./meter";

/** The wave under the indicator: the user's voice while listening and the assistant's while speaking. */
export function Wave({ visual, meter }: { visual: Visual; meter: Meter }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const visualRef = useRef(visual);
  visualRef.current = visual;

  useEffect(() => {
    let frame = 0;
    const draw = (t: number) => {
      const c = canvas.current;
      const g = c?.getContext("2d");
      if (c && g) {
        const v = visualRef.current;
        const level = v === "listening" ? meter.level("mic") : v === "speaking" || v === "false_interruption" ? meter.level("voice") : 0;
        const thinking = v === "thinking";
        const amplitude = level * 80 + (thinking ? 6 : 0);
        const middle = c.height / 2;
        g.clearRect(0, 0, c.width, c.height);
        g.strokeStyle = getComputedStyle(c).color;
        g.lineWidth = 2;
        g.beginPath();
        for (let x = 0; x <= c.width; x += 4) {
          const k = x / c.width;
          const envelope = Math.sin(Math.PI * k);
          const y =
            middle +
            envelope *
              amplitude *
              (Math.sin(x / 23 + t / 90) * 0.6 + Math.sin(x / 7.3 - t / 50) * 0.4) *
              (thinking ? Math.sin(t / 300 + k * 6) : 1);
          if (x) g.lineTo(x, y);
          else g.moveTo(x, y);
        }
        g.stroke();
      }
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [meter]);

  return <canvas className="wave" ref={canvas} width={1200} height={220} aria-hidden="true" />;
}
