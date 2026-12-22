import { situacion, type Delegacion } from "./delegaciones";
import { mediaLuna } from "./Indicador";

/**
 * Una Delegación dibujada como satélite: en curso, una luna pequeña; terminada, un
 * eclipse pequeño (que late mientras espera Reposo); fallida, el eclipse roto de
 * la avería; cancelada, apagada y a trazos.
 */
export function Satelite({ delegacion, x, y, r }: { delegacion: Delegacion; x: number; y: number; r: number }) {
  const clase = `satelite ${delegacion.state}${situacion(delegacion) === "esperando Reposo" ? " esperando" : ""}`;
  if (delegacion.state === "in_progress") {
    return (
      <g className={clase}>
        <circle className="luna" cx={x} cy={y} r={r * 0.8} />
      </g>
    );
  }
  return (
    <g className={clase}>
      <circle className="sol" cx={x} cy={y} r={r} />
      <path className="borde" d={mediaLuna(x, y, r, r * 0.32)} />
      <circle className="luna" cx={x + r * 0.3} cy={y} r={r * 0.9} />
    </g>
  );
}

/** El satélite suelto, para la fila de la columna. */
export function IconoDeDelegacion({ delegacion }: { delegacion: Delegacion }) {
  return (
    <svg className="icono-satelite" viewBox="0 0 40 40" aria-hidden="true">
      <Satelite delegacion={delegacion} x={20} y={20} r={13} />
    </svg>
  );
}
