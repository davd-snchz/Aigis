import { RTVIEvent, type BotOutputData, type TranscriptData } from "@pipecat-ai/client-js";
import { usePipecatClient, useRTVIClientEvent } from "@pipecat-ai/client-react";
import { useCallback, useEffect, useRef, useState } from "react";

/** Señalización WebRTC del backend, en el mismo origen (en desarrollo, vía el proxy de Vite). */
const OFERTA = "/api/offer";

/**
 * El micro con el procesado del navegador: el VAD, el turno y el STT corren en el servidor,
 * que recibe la voz ya limpia (ADR 0001).
 */
const PROCESADO_DEL_MICRO: MediaTrackConstraints = {
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
};

type Conexion = "desconectado" | "conectando" | "conectado";

/** Lo que manda el backend en un `server-message` con el estado del asistente. */
type MensajeDeEstado = { tipo: "estado"; estado: string; motivo?: string };

export function App() {
  const cliente = usePipecatClient();
  const [conexion, setConexion] = useState<Conexion>("desconectado");
  const [estado, setEstado] = useState<MensajeDeEstado | null>(null);
  const [pulsado, setPulsado] = useState(false);
  const [transcribiendo, setTranscribiendo] = useState(false);
  const [frase, setFrase] = useState("");
  const [respuesta, setRespuesta] = useState("");
  const pulsadoRef = useRef(false);

  const conectar = useCallback(async () => {
    if (!cliente) return;
    setConexion("conectando");
    try {
      await cliente.connect({ webrtcRequestParams: { endpoint: OFERTA } });
      const micro = cliente.tracks().local.audio;
      await micro?.applyConstraints(PROCESADO_DEL_MICRO);
      console.info("Micro:", micro?.getSettings());
    } catch (error) {
      console.error("No se pudo conectar", error);
      setConexion("desconectado");
    }
  }, [cliente]);

  useRTVIClientEvent(RTVIEvent.Connected, () => setConexion("conectado"));
  useRTVIClientEvent(RTVIEvent.Disconnected, () => {
    setConexion("desconectado");
    setEstado(null);
  });
  useRTVIClientEvent(RTVIEvent.ServerMessage, (datos: MensajeDeEstado) => {
    if (datos?.tipo !== "estado") return;
    setEstado(datos);
    // Soltar sin haber dicho nada: no hay frase que esperar.
    if (datos.estado === "reposo") setTranscribiendo(false);
  });
  useRTVIClientEvent(RTVIEvent.UserTranscript, (datos: TranscriptData) => {
    if (!datos.final) return;
    setTranscribiendo(false);
    setFrase(datos.text);
    setRespuesta("");
  });
  useRTVIClientEvent(RTVIEvent.BotOutput, (datos: BotOutputData) => {
    // Cada frase llega dos veces: al generarse («new») y al terminar de sonar («completed»).
    if (datos.output_type !== "sentence" || datos.spoken_status === "completed") return;
    setRespuesta((anterior) => (anterior ? `${anterior} ${datos.text}` : datos.text));
  });

  const pulsar = useCallback(() => {
    if (!cliente || conexion !== "conectado" || pulsadoRef.current) return;
    pulsadoRef.current = true;
    setPulsado(true);
    cliente.sendClientMessage("pulsar");
  }, [cliente, conexion]);

  const soltar = useCallback(() => {
    if (!cliente || !pulsadoRef.current) return;
    pulsadoRef.current = false;
    setPulsado(false);
    setTranscribiendo(true);
    setFrase("");
    cliente.sendClientMessage("soltar");
  }, [cliente]);

  // Mantener pulsado el espacio, con la app enfocada.
  useEffect(() => {
    const abajo = (evento: KeyboardEvent) => {
      if (evento.code !== "Space" || evento.repeat) return;
      evento.preventDefault();
      pulsar();
    };
    const arriba = (evento: KeyboardEvent) => {
      if (evento.code !== "Space") return;
      evento.preventDefault();
      soltar();
    };
    window.addEventListener("keydown", abajo);
    window.addEventListener("keyup", arriba);
    window.addEventListener("blur", soltar);
    return () => {
      window.removeEventListener("keydown", abajo);
      window.removeEventListener("keyup", arriba);
      window.removeEventListener("blur", soltar);
    };
  }, [pulsar, soltar]);

  return (
    <main>
      <header>
        <h1>Aigis</h1>
        <p className="estado" aria-live="polite">
          {conexion === "conectado" ? (estado?.estado ?? "…") : conexion}
          {estado?.motivo && <span className="motivo"> — {estado.motivo}</span>}
        </p>
      </header>

      {conexion === "desconectado" ? (
        <button className="conectar" onClick={conectar}>
          Conectar
        </button>
      ) : (
        <button
          className={pulsado ? "pulsar pulsado" : "pulsar"}
          disabled={conexion !== "conectado"}
          onPointerDown={(evento) => {
            evento.currentTarget.setPointerCapture(evento.pointerId);
            pulsar();
          }}
          onPointerUp={soltar}
          onPointerCancel={soltar}
          onContextMenu={(evento) => evento.preventDefault()}
        >
          {pulsado ? "Hablando…" : "Mantén pulsado (o el espacio) para hablar"}
        </button>
      )}

      <section className="conversacion">
        <p className="usuario">{transcribiendo ? <em>transcribiendo…</em> : frase}</p>
        <p className="asistente">{respuesta}</p>
      </section>
    </main>
  );
}
