import { situation, type Delegation } from "./delegations";
import { crescent } from "./Indicator";

/**
 * A Delegation drawn as a satellite: in progress, a small moon; completed, a small
 * eclipse (which pulses while it waits for Idle); failed, the Fault's broken
 * eclipse; cancelled, dimmed and dashed.
 */
export function Satellite({ delegation, x, y, r }: { delegation: Delegation; x: number; y: number; r: number }) {
  const className = `satellite ${delegation.state}${situation(delegation) === "esperando Reposo" ? " waiting" : ""}`;
  if (delegation.state === "in_progress") {
    return (
      <g className={className}>
        <circle className="moon" cx={x} cy={y} r={r * 0.8} />
      </g>
    );
  }
  return (
    <g className={className}>
      <circle className="sun" cx={x} cy={y} r={r} />
      <path className="rim" d={crescent(x, y, r, r * 0.32)} />
      <circle className="moon" cx={x + r * 0.3} cy={y} r={r * 0.9} />
    </g>
  );
}

/** The satellite on its own, for the row in the column. */
export function DelegationIcon({ delegation }: { delegation: Delegation }) {
  return (
    <svg className="satellite-icon" viewBox="0 0 40 40" aria-hidden="true">
      <Satellite delegation={delegation} x={20} y={20} r={13} />
    </svg>
  );
}
