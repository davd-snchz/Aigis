import { RTVIEvent } from "@pipecat-ai/client-js";
import { useRTVIClientEvent } from "@pipecat-ai/client-react";
import { useCallback, useEffect, useState } from "react";

/** Una Delegación tal como la manda el backend (en los eventos y en `/api/delegaciones`). */
export type DelegacionDelServidor = {
  id: string;
  descripcion: string;
  encargo: string;
  agente: string;
  estado: "en_curso" | "terminada" | "fallida" | "cancelada";
  /** ISO con zona, del reloj del backend. */
  inicio: string;
  fin: string | null;
  /** Lo que llevaba en curso al mandarla el backend, medido con su reloj; `null` si ya no lo está. */
  segundos_en_curso: number | null;
  resultado: { ok: boolean; texto: string } | null;
  /** Su aviso ya salió de la bandeja, aunque luego se interrumpiera. */
  anunciada: boolean;
  /** El arranque del backend que la lleva. */
  arranque: string;
};

/** La Delegación en la app: la que dio el backend o, si este se reinició, la que se perdió. */
export type Delegacion = DelegacionDelServidor & {
  /** Estaba en curso cuando el backend se reinició: se muestra cancelada. */
  perdida?: boolean;
  /** Cuándo llegó lo que se sabe de ella, con el reloj de este dispositivo (`Date.now()`). */
  recibida?: number;
};

/**
 * Segundos que lleva en curso en el instante `ahora` (`Date.now()`): lo que dijo el
 * backend más lo que ha pasado desde entonces en este dispositivo. Nunca se restan
 * los relojes de dos máquinas.
 */
export function segundosEnCurso(d: Delegacion, ahora: number): number | undefined {
  if (d.segundos_en_curso == null || d.recibida === undefined) return undefined;
  return d.segundos_en_curso + (ahora - d.recibida) / 1000;
}

/** Lo que dice la fila de una Delegación. */
export type Situacion = "trabajando" | "esperando Reposo" | "anunciado" | "cancelada";

export function situacion(d: Delegacion): Situacion {
  if (d.estado === "en_curso") return "trabajando";
  if (d.estado === "cancelada") return "cancelada";
  return d.anunciada ? "anunciado" : "esperando Reposo";
}

/** Cualquier `server-message` del gestor de Delegaciones: `alta`, `estado`, `anunciada`… (`src/eclipse/protocolo.py`). */
type MensajeDeDelegacion = { tipo: "delegacion"; evento: string; delegacion: DelegacionDelServidor };

/**
 * La app recuerda lo que vio: el backend no guarda las Delegaciones y, si se
 * reinicia, las pierde. Así puede mostrar como canceladas las que estaban en curso.
 */
const CLAVE = "delegaciones";

/** Las terminadas más antiguas se olvidan: solo se guardan las últimas. */
const MAXIMO = 30;

const clave = (d: { arranque: string; id: string }) => `${d.arranque}:${d.id}`;

function leer(): Delegacion[] {
  try {
    const guardadas = JSON.parse(localStorage.getItem(CLAVE) ?? "[]");
    return Array.isArray(guardadas) ? guardadas : [];
  } catch {
    return [];
  }
}

/**
 * Funde lo que llega del backend con lo que la app ya sabía de esa Delegación.
 * Los eventos y la lista pedida por HTTP pueden llegar desordenados: una
 * Delegación nunca vuelve a estar en curso ni deja de estar anunciada.
 */
function fundir(sabida: Delegacion | undefined, llega: DelegacionDelServidor, recibida: number): Delegacion {
  if (!sabida) return { ...llega, recibida };
  const atrasada = sabida.estado !== "en_curso" && llega.estado === "en_curso";
  return { ...(atrasada ? sabida : { ...llega, recibida }), anunciada: sabida.anunciada || llega.anunciada };
}

/** Las que seguían en curso en un arranque anterior del backend se perdieron con él. */
function marcarPerdidas(delegaciones: Delegacion[], arranque: string): Delegacion[] {
  return delegaciones.map((d) =>
    d.arranque !== arranque && d.estado === "en_curso" ? { ...d, estado: "cancelada", perdida: true } : d,
  );
}

function recortar(delegaciones: Delegacion[]): Delegacion[] {
  const ordenadas = [...delegaciones].sort((a, b) => Date.parse(b.inicio) - Date.parse(a.inicio));
  return ordenadas.filter((d, i) => i < MAXIMO || d.estado === "en_curso");
}

/**
 * Las Delegaciones que muestra la app, de la más nueva a la más vieja. Se
 * alimentan de los eventos RTVI del gestor y, al conectar, de `/api/delegaciones`
 * (por si algo cambió sin conexión o el backend se reinició).
 */
export function useDelegaciones(listo: boolean): Delegacion[] {
  const [delegaciones, setDelegaciones] = useState<Delegacion[]>(leer);

  const recibir = useCallback((arranque: string, llegan: DelegacionDelServidor[]) => {
    setDelegaciones((actuales) => {
      const porClave = new Map(actuales.map((d) => [clave(d), d]));
      const recibida = Date.now();
      for (const d of llegan) porClave.set(clave(d), fundir(porClave.get(clave(d)), d, recibida));
      return recortar(marcarPerdidas([...porClave.values()], arranque));
    });
  }, []);

  useEffect(() => {
    localStorage.setItem(CLAVE, JSON.stringify(delegaciones));
  }, [delegaciones]);

  // Al abrir la app y en cada conexión: lo que el backend lleva ahora.
  useEffect(() => {
    if (!listo) return;
    let vigente = true;
    fetch("/api/delegaciones")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((lista: { arranque: string; delegaciones: DelegacionDelServidor[] }) => {
        if (vigente) recibir(lista.arranque, lista.delegaciones);
      })
      .catch((error) => console.warn("No se pudieron pedir las Delegaciones", error));
    return () => {
      vigente = false;
    };
  }, [listo, recibir]);

  useRTVIClientEvent(RTVIEvent.ServerMessage, (datos: MensajeDeDelegacion) => {
    if (datos?.tipo === "delegacion" && datos.delegacion) recibir(datos.delegacion.arranque, [datos.delegacion]);
  });

  return delegaciones;
}
