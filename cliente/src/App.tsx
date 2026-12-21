import marcaPequena from "@marca/assets/mark-eclipse-small.svg?raw";
import { useEffect, useState, type PointerEvent } from "react";

import { useAsistente, type Entrada, type Latencias, type Visual } from "./asistente";
import { Eclipse } from "./Eclipse";
import { Onda } from "./Onda";
import { useMantenerPantalla } from "./pantalla";
import { useTema } from "./tema";

const PALABRA: Record<Visual, string> = {
  desconectado: "sin conexión",
  otro_dispositivo: "en otro dispositivo",
  conectando: "conectando",
  dormido: "dormido",
  despertando: "despertando",
  averia: "avería",
  reposo: "en reposo",
  escuchando: "escuchando",
  pensando: "pensando",
  hablando: "hablando",
  interrupcion_falsa: "¿decías?",
};

const INDICACION: Record<Visual, string> = {
  desconectado: "toca para conectar",
  otro_dispositivo: "la conversación sigue en otro dispositivo · toca para hablar desde aquí",
  conectando: "conectando con el asistente…",
  dormido: "sin modelos cargados · pulsa para despertar",
  despertando: "cargando los modelos · aún no escucha",
  averia: "los modelos no arrancan",
  reposo: "mantén pulsado en cualquier parte del panel",
  escuchando: "suelta para terminar tu Turno",
  pensando: "mantén pulsado para hablar",
  hablando: "mantén pulsado para hablar",
  interrupcion_falsa: "baja la voz mientras decide si le has interrumpido",
};

/** En manos libres el escenario no se mantiene pulsado: se habla sin más, y tocarlo calla. */
const INDICACION_MANOS_LIBRES: Partial<Record<Visual, string>> = {
  reposo: "habla cuando quieras",
  escuchando: "te escucho · termina la frase y espera",
  pensando: "habla o toca para callar",
  hablando: "habla o toca para callar",
  interrupcion_falsa: "sigue hablando para interrumpir · si no, recupera el volumen",
};

/**
 * La marca pequeña (para ≤ 24 px, con el borde más grueso) en el color del texto del
 * tema: viene en tinta, y en el tema oscuro tiene que ir en papel.
 */
const MARCA = marcaPequena.replaceAll("#0A0A0A", "currentColor");

/** Las etapas del Bucle de voz, en orden. */
const ETAPAS = ["escuchar", "transcribir", "pensar", "hablar"] as const;

/** El nombre del producto sale del manifest, que el backend rellena con `nombre_producto`. */
function useNombreDelProducto(): string {
  const [nombre, setNombre] = useState("");
  useEffect(() => {
    fetch("/manifest.webmanifest")
      .then((r) => r.json())
      .then((m: { name?: string }) => {
        setNombre(m.name ?? "");
        document.title = m.name ?? "";
      })
      .catch(() => undefined);
  }, []);
  return nombre;
}

export function App() {
  const asistente = useAsistente();
  const { visual, conexion, modo, pulsado, transcribiendo, tachado, registro, medidor } = asistente;
  const [tema, cambiarTema] = useTema();
  const nombre = useNombreDelProducto();

  const manosLibres = modo === "manos_libres";
  useMantenerPantalla(manosLibres);

  // Mantener pulsado el espacio, con la app enfocada (solo en push-to-talk); Esc calla.
  useEffect(() => {
    const abajo = (evento: KeyboardEvent) => {
      if (evento.code === "Escape") {
        if (!evento.repeat) asistente.callar(evento.timeStamp);
        return;
      }
      if (evento.code !== "Space") return;
      if (visual === "otro_dispositivo") {
        // Volver a tomar la conversación desde aquí.
        evento.preventDefault();
        if (!evento.repeat) void asistente.conectar();
        return;
      }
      if (manosLibres) return;
      evento.preventDefault();
      if (!evento.repeat) asistente.pulsar(evento.timeStamp);
    };
    const arriba = (evento: KeyboardEvent) => {
      if (evento.code !== "Space" || manosLibres) return;
      evento.preventDefault();
      asistente.soltar();
    };
    window.addEventListener("keydown", abajo);
    window.addEventListener("keyup", arriba);
    window.addEventListener("blur", asistente.soltar);
    return () => {
      window.removeEventListener("keydown", abajo);
      window.removeEventListener("keyup", arriba);
      window.removeEventListener("blur", asistente.soltar);
    };
  }, [asistente.pulsar, asistente.soltar, asistente.callar, asistente.conectar, manosLibres, visual]);

  // Todo el escenario sirve para pulsar y mantener; en manos libres, para callar (o Despertar).
  const pulsarEscenario = (evento: PointerEvent<HTMLElement>) => {
    if (evento.button !== 0 || (evento.target as HTMLElement).closest("button")) return;
    if (conexion === "desconectado" || visual === "otro_dispositivo") {
      // Sin conexión, o la conversación está en otro dispositivo: tocar la toma desde aquí.
      void asistente.conectar();
      return;
    }
    if (manosLibres) {
      if (visual === "dormido") asistente.despertar();
      else asistente.callar(evento.timeStamp);
      return;
    }
    evento.currentTarget.setPointerCapture(evento.pointerId);
    asistente.pulsar(evento.timeStamp);
  };

  const etapa = transcribiendo
    ? "transcribir"
    : ({ escuchando: "escuchar", pensando: "pensar", hablando: "hablar", interrupcion_falsa: "hablar" } as Partial<Record<Visual, string>>)[visual];
  const ultimoUsuario = [...registro].reverse().find((e) => e.quien === "usuario");
  const ultimoAsistente = [...registro].reverse().find((e) => e.quien === "asistente");
  const respuestaVigente = ultimoAsistente && (!ultimoUsuario || ultimoAsistente.id > ultimoUsuario.id);
  const despierto = ["reposo", "escuchando", "pensando", "hablando", "interrupcion_falsa"].includes(visual);

  return (
    <div className="app">
      <div className="regla-superior" />
      <header className="barra">
        <span className="marca" aria-hidden="true" dangerouslySetInnerHTML={{ __html: MARCA }} />
        <span className="nombre">{nombre}</span>
        <span className="hueco" />
        <button
          className="interruptor mono"
          onClick={asistente.cambiarModo}
          aria-pressed={modo === "manos_libres"}
          title="Cambiar el Modo de escucha"
        >
          <span>Push-to-talk</span>
          <span className="pista" />
          <span>Manos libres</span>
        </button>
        <button
          className="boton mono callar"
          onClick={(evento) => asistente.callar(evento.timeStamp)}
          disabled={!["hablando", "interrupcion_falsa", "pensando"].includes(visual)}
          title="Callar (Esc)"
        >
          Callar
        </button>
        <button className="boton mono dormir" onClick={asistente.dormir} disabled={!despierto && visual !== "despertando"}>
          Dormir
        </button>
        <button className="boton mono tema" onClick={cambiarTema} title="Cambiar tema (T)">
          {tema === "oscuro" ? <IconoSol /> : <IconoLuna />}
          <span>{tema === "oscuro" ? "Claro" : "Oscuro"}</span>
        </button>
      </header>

      <main
        className={pulsado ? "escenario sostenido" : "escenario"}
        onPointerDown={pulsarEscenario}
        onPointerUp={asistente.soltar}
        onPointerCancel={asistente.soltar}
        onContextMenu={(evento) => evento.preventDefault()}
      >
        <div className="esquina mono">
          {(manosLibres && INDICACION_MANOS_LIBRES[visual]) || INDICACION[visual]}
          {!manosLibres && ["reposo", "pensando", "hablando"].includes(visual) && (
            <span className="solo-teclado"> · espacio</span>
          )}
          {manosLibres && ["pensando", "hablando", "interrupcion_falsa"].includes(visual) && <span className="solo-teclado"> · esc</span>}
        </div>
        <div className="heroe">
          <div className="contenedor-eclipse">
            <Eclipse visual={visual} medidor={medidor} />
          </div>
          <span className={tachado ? "palabra serif tachada" : "palabra serif"} aria-live="polite">
            {PALABRA[visual]}
          </span>
        </div>
        <Onda visual={visual} medidor={medidor} />
        <div className="frase">
          {visual === "averia" ? (
            <div className="averia">
              <p>{asistente.motivo}</p>
              <button className="boton mono" onClick={asistente.reintentar}>
                Reintentar
              </button>
            </div>
          ) : (
            <>
              <div className="usuario">
                {transcribiendo ? "transcribiendo…" : ultimoUsuario && <TextoDeLaEntrada entrada={ultimoUsuario} />}
              </div>
              {respuestaVigente && <div>{ultimoAsistente.texto}</div>}
            </>
          )}
        </div>
        <div className="primer-plano mono">la app solo funciona en primer plano</div>
      </main>

      <aside className="columna">
        <section className="seccion">
          <h3 className="mono">Bucle de voz</h3>
          <div className="bucle mono">
            {ETAPAS.map((e) => (
              <div key={e} className={e === etapa ? "activa" : undefined}>
                {e}
              </div>
            ))}
          </div>
        </section>
        <section className="seccion">
          <h3 className="mono">Delegaciones</h3>
          <div className="vacio">Nada delegado.</div>
        </section>
        <section className="registro" aria-label="Registro de la conversación">
          {[...registro].reverse().map((entrada) => (
            <EntradaDelRegistro key={entrada.id} entrada={entrada} nombre={nombre} />
          ))}
        </section>
      </aside>
    </div>
  );
}

const hora = (d: Date) => d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const segundos = (s: number) => `${s.toLocaleString("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} s`;

function latencias(l: Latencias): string[] {
  const partes = [];
  if (l.transcripcion !== undefined) partes.push(`transcrito en ${segundos(l.transcripcion)}`);
  if (l.respuesta !== undefined) partes.push(`${l.respuestaPorAviso ? "aviso de voz" : "primer audio"} en ${segundos(l.respuesta)}`);
  if (l.silencio !== undefined) partes.push(`callado en ${Math.round(l.silencio * 1000)} ms`);
  if (l.bajada !== undefined) partes.push(`voz bajada en ${Math.round(l.bajada * 1000)} ms`);
  if (l.recuperacion !== undefined) partes.push(`volumen recuperado en ${Math.round(l.recuperacion * 1000)} ms`);
  return partes;
}

function EntradaDelRegistro({ entrada, nombre }: { entrada: Entrada; nombre: string }) {
  const quien = entrada.quien === "usuario" ? "Tú" : nombre;
  return (
    <div className="entrada">
      <div className="mono meta">{[quien, hora(entrada.hora), ...latencias(entrada.latencias)].join(" · ")}</div>
      <TextoDeLaEntrada entrada={entrada} />
    </div>
  );
}

/** El texto de una entrada, con «+» delante de lo que se le unió (Unión de Turnos). */
function TextoDeLaEntrada({ entrada }: { entrada: Entrada }) {
  return (
    <>
      {entrada.texto}
      {entrada.unido?.map((parte, i) => (
        <span key={i}>
          {" "}
          <span className="union">+</span> {parte}
        </span>
      ))}
    </>
  );
}

function IconoSol() {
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

function IconoLuna() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M13 10.2A5.6 5.6 0 0 1 5.8 3a5.6 5.6 0 1 0 7.2 7.2Z" fill="none" stroke="currentColor" strokeWidth="1.2" />
    </svg>
  );
}
