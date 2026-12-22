import { RTVIEvent } from "@pipecat-ai/client-js";
import { useRTVIClientEvent } from "@pipecat-ai/client-react";
import { useCallback, useEffect, useState } from "react";

/** A Delegation as the backend sends it (in the events and in `/api/delegations`). */
export type ServerDelegation = {
  id: string;
  description: string;
  brief: string;
  agent: string;
  state: "in_progress" | "completed" | "failed" | "cancelled";
  /** ISO with time zone, from the backend's clock. */
  start: string;
  end: string | null;
  /** How long it had been in progress when the backend sent it, by its clock; `null` if it no longer is. */
  seconds_in_progress: number | null;
  result: { ok: boolean; text: string } | null;
  /** Its notice already left the inbox, even if it was interrupted afterwards. */
  announced: boolean;
  /** The backend boot running it. */
  boot: string;
};

/** The Delegation in the app: the one the backend gave or, if it restarted, the one that was lost. */
export type Delegation = ServerDelegation & {
  /** It was in progress when the backend restarted: it is shown as cancelled. */
  lost?: boolean;
  /** When what is known about it arrived, by this device's clock (`Date.now()`). */
  received?: number;
};

/**
 * Seconds it has been in progress at instant `now` (`Date.now()`): what the backend
 * said plus what has passed on this device since. The clocks of two machines are
 * never subtracted.
 */
export function secondsInProgress(d: Delegation, now: number): number | undefined {
  if (d.seconds_in_progress == null || d.received === undefined) return undefined;
  return d.seconds_in_progress + (now - d.received) / 1000;
}

/** What a Delegation's row says (UI text). */
export type Situation = "trabajando" | "esperando Reposo" | "anunciado" | "cancelada";

export function situation(d: Delegation): Situation {
  if (d.state === "in_progress") return "trabajando";
  if (d.state === "cancelled") return "cancelada";
  return d.announced ? "anunciado" : "esperando Reposo";
}

/** Any `server-message` from the Delegation manager: `created`, `state`, `announced`… (`src/eclipse/protocol.py`). */
type DelegationMessage = { type: "delegation"; event: string; delegation: ServerDelegation };

/**
 * The app remembers what it saw: the backend doesn't store the Delegations and loses
 * them if it restarts. That way it can show those that were in progress as cancelled.
 */
const KEY = "delegations";

/** The oldest finished ones are forgotten: only the latest are kept. */
const MAXIMUM = 30;

const key = (d: { boot: string; id: string }) => `${d.boot}:${d.id}`;

function read(): Delegation[] {
  try {
    const stored = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(stored) ? stored : [];
  } catch {
    return [];
  }
}

/**
 * Merges what arrives from the backend with what the app already knew of that
 * Delegation. The events and the list asked for over HTTP can arrive out of order:
 * a Delegation never goes back to in progress nor stops being announced.
 */
function merge(known: Delegation | undefined, arriving: ServerDelegation, received: number): Delegation {
  if (!known) return { ...arriving, received };
  const stale = known.state !== "in_progress" && arriving.state === "in_progress";
  return { ...(stale ? known : { ...arriving, received }), announced: known.announced || arriving.announced };
}

/** Those still in progress in an earlier backend boot were lost with it. */
function markLost(delegations: Delegation[], boot: string): Delegation[] {
  return delegations.map((d) =>
    d.boot !== boot && d.state === "in_progress" ? { ...d, state: "cancelled", lost: true } : d,
  );
}

function trim(delegations: Delegation[]): Delegation[] {
  const sorted = [...delegations].sort((a, b) => Date.parse(b.start) - Date.parse(a.start));
  return sorted.filter((d, i) => i < MAXIMUM || d.state === "in_progress");
}

/**
 * The Delegations the app shows, from the newest to the oldest. They are fed by the
 * manager's RTVI events and, on connecting, by `/api/delegations` (in case something
 * changed without a connection or the backend restarted).
 */
export function useDelegations(ready: boolean): Delegation[] {
  const [delegations, setDelegations] = useState<Delegation[]>(read);

  const receive = useCallback((boot: string, arriving: ServerDelegation[]) => {
    setDelegations((current) => {
      const byKey = new Map(current.map((d) => [key(d), d]));
      const received = Date.now();
      for (const d of arriving) byKey.set(key(d), merge(byKey.get(key(d)), d, received));
      return trim(markLost([...byKey.values()], boot));
    });
  }, []);

  useEffect(() => {
    localStorage.setItem(KEY, JSON.stringify(delegations));
  }, [delegations]);

  // On opening the app and on every connection: what the backend has now.
  useEffect(() => {
    if (!ready) return;
    let current = true;
    fetch("/api/delegations")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((list: { boot: string; delegations: ServerDelegation[] }) => {
        if (current) receive(list.boot, list.delegations);
      })
      .catch((error) => console.warn("No se pudieron pedir las Delegaciones", error));
    return () => {
      current = false;
    };
  }, [ready, receive]);

  useRTVIClientEvent(RTVIEvent.ServerMessage, (data: DelegationMessage) => {
    if (data?.type === "delegation" && data.delegation) receive(data.delegation.boot, [data.delegation]);
  });

  return delegations;
}
