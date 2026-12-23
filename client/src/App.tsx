import smallMark from "@brand/assets/mark-eclipse-small.svg?raw";
import { useEffect, useState, type PointerEvent } from "react";

import { useAssistant, type Entry, type Latencies, type Visual } from "./assistant";
import { secondsInProgress, situation, useDelegations, type Delegation } from "./delegations";
import { Indicator } from "./Indicator";
import { DelegationIcon } from "./Satellite";
import { useKeepScreenOn } from "./screen";
import { useTheme } from "./theme";
import { Wave } from "./Wave";

/** The state word (UI text). */
const WORD: Record<Visual, string> = {
  disconnected: "sin conexión",
  other_device: "en otro dispositivo",
  connecting: "conectando",
  asleep: "dormido",
  waking: "despertando",
  fault: "avería",
  idle: "en reposo",
  listening: "escuchando",
  thinking: "pensando",
  speaking: "hablando",
  false_interruption: "¿decías?",
};

/** The hint in the stage's corner (UI text). */
const HINT: Record<Visual, string> = {
  disconnected: "toca para conectar",
  other_device: "la conversación sigue en otro dispositivo · toca para hablar desde aquí",
  connecting: "conectando con el asistente…",
  asleep: "sin modelos cargados · pulsa para despertar",
  waking: "cargando los modelos · aún no escucha",
  fault: "los modelos no arrancan",
  idle: "mantén pulsado en cualquier parte del panel",
  listening: "suelta para terminar tu Turno",
  thinking: "mantén pulsado para hablar",
  speaking: "mantén pulsado para hablar",
  false_interruption: "baja la voz mientras decide si le has interrumpido",
};

/** In hands-free the stage isn't held down: you just speak, and touching it hushes. */
const HANDS_FREE_HINT: Partial<Record<Visual, string>> = {
  idle: "habla cuando quieras",
  listening: "te escucho · termina la frase y espera",
  thinking: "habla o toca para callar",
  speaking: "habla o toca para callar",
  false_interruption: "sigue hablando para interrumpir · si no, recupera el volumen",
};

/**
 * The small brand mark (for ≤ 24 px, with the thicker rim) in the theme's text
 * colour: it comes in ink, and in the dark theme it has to be in paper.
 */
const MARK = smallMark.replaceAll("#0A0A0A", "currentColor");

/** The Voice loop's stages, in order. */
const STAGES = ["listen", "transcribe", "think", "speak"] as const;
type Stage = (typeof STAGES)[number];

/** The stages' labels (UI text). */
const STAGE_LABEL: Record<Stage, string> = {
  listen: "escuchar",
  transcribe: "transcribir",
  think: "pensar",
  speak: "hablar",
};

/**
 * What the backend puts in the manifest from `config.toml`: the product name
 * (`product_name`) and where the source code is (`source_url`).
 */
function useManifest(): { name: string; sourceUrl: string } {
  const [manifest, setManifest] = useState({ name: "", sourceUrl: "" });
  useEffect(() => {
    fetch("/manifest.webmanifest")
      .then((r) => r.json())
      .then((m: { name?: string; source_url?: string }) => {
        setManifest({ name: m.name ?? "", sourceUrl: m.source_url ?? "" });
        document.title = m.name ?? "";
      })
      .catch(() => undefined);
  }, []);
  return manifest;
}

export function App() {
  const assistant = useAssistant();
  const { visual, connection, mode, pressed, transcribing, struck, log, meter } = assistant;
  const [theme, toggleTheme] = useTheme();
  const { name, sourceUrl } = useManifest();
  const delegations = useDelegations(assistant.ready);

  const handsFree = mode === "hands_free";
  const audioBlocked = assistant.audioBlocked && connection === "connected";
  useKeepScreenOn(handsFree);

  // Hold the space bar down, with the app focused (push-to-talk only); Esc hushes.
  useEffect(() => {
    const down = (event: KeyboardEvent) => {
      if (event.code === "Escape") {
        if (!event.repeat) assistant.hush(event.timeStamp);
        return;
      }
      if (event.code !== "Space") return;
      if (visual === "other_device") {
        // Take the conversation back from here.
        event.preventDefault();
        if (!event.repeat) void assistant.connect();
        return;
      }
      if (handsFree) return;
      event.preventDefault();
      if (!event.repeat) assistant.press(event.timeStamp);
    };
    const up = (event: KeyboardEvent) => {
      if (event.code !== "Space" || handsFree) return;
      event.preventDefault();
      assistant.release();
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", assistant.release);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", assistant.release);
    };
  }, [assistant.press, assistant.release, assistant.hush, assistant.connect, handsFree, visual]);

  // The whole stage can be pressed and held; in hands-free, it hushes (or Wakes).
  const pressStage = (event: PointerEvent<HTMLElement>) => {
    if (event.button !== 0 || (event.target as HTMLElement).closest("button")) return;
    if (connection === "disconnected" || visual === "other_device") {
      // Disconnected, or the conversation is on another device: touching takes it from here.
      void assistant.connect();
      return;
    }
    if (handsFree) {
      if (visual === "asleep") assistant.wake();
      else assistant.hush(event.timeStamp);
      return;
    }
    event.currentTarget.setPointerCapture(event.pointerId);
    assistant.press(event.timeStamp);
  };

  const stage: Stage | undefined = transcribing
    ? "transcribe"
    : ({ listening: "listen", thinking: "think", speaking: "speak", false_interruption: "speak" } as Partial<Record<Visual, Stage>>)[visual];
  const lastUser = [...log].reverse().find((e) => e.who === "user");
  const lastAssistant = [...log].reverse().find((e) => e.who === "assistant");
  const currentResponse = lastAssistant && (!lastUser || lastAssistant.id > lastUser.id);
  const awake = ["idle", "listening", "thinking", "speaking", "false_interruption"].includes(visual);

  return (
    <div className="app">
      <div className="top-rule" />
      <header className="bar">
        <span className="brand-mark" aria-hidden="true" dangerouslySetInnerHTML={{ __html: MARK }} />
        <span className="name">{name}</span>
        <span className="spacer" />
        <button
          className="switch mono"
          onClick={assistant.toggleMode}
          aria-pressed={mode === "hands_free"}
          title="Cambiar el Modo de escucha"
        >
          <span>Push-to-talk</span>
          <span className="track" />
          <span>Manos libres</span>
        </button>
        <button
          className="button mono hush"
          onClick={(event) => assistant.hush(event.timeStamp)}
          disabled={!["speaking", "false_interruption", "thinking"].includes(visual)}
          title="Callar (Esc)"
        >
          Callar
        </button>
        <button className="button mono sleep" onClick={assistant.sleep} disabled={!awake && visual !== "waking"}>
          Dormir
        </button>
        <button className="button mono theme" onClick={toggleTheme} title="Cambiar tema (T)">
          {theme === "dark" ? <SunIcon /> : <MoonIcon />}
          <span>{theme === "dark" ? "Claro" : "Oscuro"}</span>
        </button>
      </header>

      <main
        className={pressed ? "stage held" : "stage"}
        onPointerDown={pressStage}
        onPointerUp={assistant.release}
        onPointerCancel={assistant.release}
        onContextMenu={(event) => event.preventDefault()}
      >
        <div className="corner mono">
          {audioBlocked ? (
            // The browser doesn't let the voice play until the page is touched.
            "toca para activar el audio"
          ) : (
            <>
              {(handsFree && HANDS_FREE_HINT[visual]) || HINT[visual]}
              {!handsFree && ["idle", "thinking", "speaking"].includes(visual) && (
                <span className="keyboard-only"> · espacio</span>
              )}
              {handsFree && ["thinking", "speaking", "false_interruption"].includes(visual) && <span className="keyboard-only"> · esc</span>}
            </>
          )}
        </div>
        <div className="hero">
          <div className="indicator-box">
            <Indicator visual={visual} meter={meter} delegations={delegations} />
          </div>
          <span className={struck ? "word serif struck" : "word serif"} aria-live="polite">
            {WORD[visual]}
          </span>
        </div>
        <Wave visual={visual} meter={meter} />
        <div className="phrase">
          {visual === "fault" ? (
            <div className="fault">
              <p>{assistant.reason}</p>
              <button className="button mono" onClick={assistant.retry}>
                Reintentar
              </button>
            </div>
          ) : (
            <>
              <div className="user">
                {transcribing ? "transcribiendo…" : lastUser && <EntryText entry={lastUser} />}
              </div>
              {currentResponse && <div>{lastAssistant.text}</div>}
            </>
          )}
        </div>
        <div className="foreground-only mono">la app solo funciona en primer plano</div>
      </main>

      <aside className="column">
        <section className="section">
          <h3 className="mono">Bucle de voz</h3>
          <div className="loop mono">
            {STAGES.map((s) => (
              <div key={s} className={s === stage ? "active" : undefined}>
                {STAGE_LABEL[s]}
              </div>
            ))}
          </div>
        </section>
        <section className="section">
          <h3 className="mono">Delegaciones</h3>
          {delegations.length ? (
            <DelegationList delegations={delegations} />
          ) : (
            <div className="empty">Nada delegado.</div>
          )}
        </section>
        <section className="log" aria-label="Registro de la conversación">
          {[...log].reverse().map((entry) => (
            <LogEntry key={entry.id} entry={entry} name={name} />
          ))}
        </section>
        {sourceUrl && (
          // AGPL-3.0 §13: whoever uses the app over the network can get its source.
          <a className="source mono" href={sourceUrl} target="_blank" rel="noreferrer">
            código fuente
          </a>
        )}
      </aside>
    </div>
  );
}

/** A clock that ticks every second while needed (for the time of those in progress). */
function useNow(active: boolean): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!active) return;
    const clock = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(clock);
  }, [active]);
  return now;
}

function duration(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
}

/**
 * How long it has been going (in progress, counted with this device's clock from what
 * the backend said) or how long it took (the two marks, from the backend's clock).
 */
function elapsed(d: Delegation, now: number): string {
  if (d.state === "in_progress") {
    const seconds = secondsInProgress(d, now);
    return seconds === undefined ? "" : duration(seconds);
  }
  if (d.end) return duration((Date.parse(d.end) - Date.parse(d.start)) / 1000);
  return "";
}

/**
 * One row per Delegation; touching it expands or collapses the brief and the full
 * result. The most recent one with a result comes expanded: the voice notice says the
 * detail is in the app, and it has to be seen there without looking for it.
 */
function DelegationList({ delegations }: { delegations: Delegation[] }) {
  // What the user has opened or closed by hand; the rest follows the default.
  const [chosen, setChosen] = useState<Map<string, boolean>>(() => new Map());
  const now = useNow(delegations.some((d) => d.state === "in_progress"));
  const lastWithResult = delegations.find((d) => d.result);
  const key = (d: Delegation) => `${d.boot}:${d.id}`;
  const isOpen = (d: Delegation) => chosen.get(key(d)) ?? d === lastWithResult;
  const toggle = (d: Delegation) => setChosen((c) => new Map(c).set(key(d), !isOpen(d)));
  return (
    <ul className="delegations">
      {delegations.map((d) => {
        const open = isOpen(d);
        return (
          <li key={key(d)} className={`delegation ${d.state}`} data-situation={situation(d)}>
            <button className="header" onClick={() => toggle(d)} aria-expanded={open}>
              <DelegationIcon delegation={d} />
              <span className="description">{d.description || d.brief}</span>
              <span className="mono time">{elapsed(d, now)}</span>
              <span />
              <span className="mono meta">
                {[d.agent, d.state === "failed" ? "fallida" : null, situation(d)].filter(Boolean).join(" · ")}
              </span>
              <span className="mono meta expand" aria-hidden>
                {open ? "ocultar" : d.result ? "ver resultado" : "detalle"}
              </span>
            </button>
            {open && <DelegationDetail delegation={d} />}
          </li>
        );
      })}
    </ul>
  );
}

function DelegationDetail({ delegation: d }: { delegation: Delegation }) {
  return (
    <div className="detail">
      <p className="mono meta">Encargo · {clockTime(new Date(d.start))}</p>
      <p>{d.brief}</p>
      {d.result && (
        <>
          <p className="mono meta">
            {d.result.ok ? "Resultado" : "Motivo del fallo"}
            {d.end && ` · ${clockTime(new Date(d.end))}`}
          </p>
          <p className="result">{d.result.text}</p>
        </>
      )}
      {d.state === "cancelled" && (
        <p className="mono meta">{d.lost ? "Se perdió al reiniciarse el backend." : "Cancelada antes de terminar."}</p>
      )}
      {d.state === "in_progress" && <p className="mono meta">Aún trabajando.</p>}
    </div>
  );
}

const clockTime = (d: Date) => d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const seconds = (s: number) => `${s.toLocaleString("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} s`;

/** A Turn's latencies, as the log shows them (UI text). */
function latencies(l: Latencies): string[] {
  const parts = [];
  if (l.transcript !== undefined) parts.push(`transcrito en ${seconds(l.transcript)}`);
  if (l.response !== undefined) parts.push(`${l.responseByNotice ? "aviso de voz" : "primer audio"} en ${seconds(l.response)}`);
  if (l.silence !== undefined) parts.push(`callado en ${Math.round(l.silence * 1000)} ms`);
  if (l.lowering !== undefined) parts.push(`voz bajada en ${Math.round(l.lowering * 1000)} ms`);
  if (l.recovery !== undefined) parts.push(`volumen recuperado en ${Math.round(l.recovery * 1000)} ms`);
  return parts;
}

function LogEntry({ entry, name }: { entry: Entry; name: string }) {
  const who = entry.who === "user" ? "Tú" : name;
  return (
    <div className="entry">
      <div className="mono meta">{[who, clockTime(entry.time), ...latencies(entry.latencies)].join(" · ")}</div>
      <EntryText entry={entry} />
    </div>
  );
}

/** An entry's text, with «+» before what was merged into it (Turn merge). */
function EntryText({ entry }: { entry: Entry }) {
  return (
    <>
      {entry.text}
      {entry.merged?.map((part, i) => (
        <span key={i}>
          {" "}
          <span className="merge-mark">+</span> {part}
        </span>
      ))}
    </>
  );
}

function SunIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="3.2" fill="none" stroke="currentColor" strokeWidth="1.2" />
      <path
        d="M8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.4 1.4M11.6 11.6 13 13M3 13l1.4-1.4M11.6 4.4 13 3"
        stroke="currentColor"
        strokeWidth="1.2"
        strokeLinecap="round"
      />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M13 10.2A5.6 5.6 0 0 1 5.8 3a5.6 5.6 0 1 0 7.2 7.2Z" fill="none" stroke="currentColor" strokeWidth="1.2" />
    </svg>
  );
}
