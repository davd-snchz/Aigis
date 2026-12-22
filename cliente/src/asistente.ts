import { RTVIEvent, type BotOutputData, type Participant, type TranscriptData } from "@pipecat-ai/client-js";
import { usePipecatClient, useRTVIClientEvent } from "@pipecat-ai/client-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Altavoz } from "./altavoz";
import { Medidor } from "./medidor";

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

export type Conexion = "desconectado" | "conectando" | "conectado";

/** El Modo de escucha. Se recuerda entre visitas y se le dice al backend al conectar y al cambiarlo. */
export type Modo = "push_to_talk" | "manos_libres";

const CLAVE_DEL_MODO = "modo";

/** Lo que manda el backend en un `server-message` con el estado del asistente. */
type MensajeDeEstado = { tipo: "estado"; estado: string; motivo?: string };

/**
 * Los otros `server-message` del backend (su forma está en `src/eclipse/protocolo.py`): el Turno del asistente interrumpido tal
 * como queda (lo dicho y «—», o vacío si no llegó a decir nada), la Unión de Turnos
 * y, en manos libres, la posible Interrupción (bajar la voz a `ganancia`) y el aviso
 * de que era falsa (recuperar el volumen).
 */
type MensajeDelServidor =
  | MensajeDeEstado
  | { tipo: "corte"; texto: string }
  | { tipo: "union"; texto: string }
  | { tipo: "posible_interrupcion"; ganancia: number }
  | { tipo: "recuperar_volumen" }
  /** Otro dispositivo ha tomado la conversación: el backend cierra esta conexión. */
  | { tipo: "otro_dispositivo" }
  /** Se ha pulsado la tecla global de push-to-talk: la voz se calla aquí, como al pulsar en la app. */
  | { tipo: "vaciar_reproduccion" };

/** Lo que muestran el indicador y la palabra del estado. */
export type Visual =
  | "desconectado"
  | "otro_dispositivo"
  | "conectando"
  | "dormido"
  | "despertando"
  | "averia"
  | "reposo"
  | "escuchando"
  | "pensando"
  | "hablando"
  | "interrupcion_falsa";

const VISUALES = new Set<string>(["dormido", "despertando", "averia", "reposo", "escuchando", "pensando", "hablando"]);

/**
 * Latencias de un Turno, medidas con el reloj del propio cliente: desde que se
 * suelta hasta que llega la transcripción y hasta que empieza a sonar la respuesta.
 * Nunca se restan marcas de dos máquinas.
 */
export type Latencias = {
  transcripcion?: number;
  respuesta?: number;
  /** La respuesta se midió al llegar el aviso de que el asistente habla, no en el audio. */
  respuestaPorAviso?: boolean;
  /** Desde el gesto de interrumpir (pulsar o Callar) hasta que la voz queda en silencio. */
  silencio?: number;
  /** Manos libres: desde que el micro oye voz hasta que la del asistente baja. */
  bajada?: number;
  /** Interrupción falsa: desde que el micro deja de oír voz hasta que la del asistente recupera el volumen. */
  recuperacion?: number;
};

export type Entrada = {
  id: number;
  quien: "usuario" | "asistente";
  hora: Date;
  texto: string;
  /** Lo que se le unió después (Unión de Turnos): se muestra tras un «+». */
  unido?: string[];
  latencias: Latencias;
};

/** Cuánto se ve tachada la palabra del estado tras una Interrupción. */
const TACHADO_MS = 1500;

/**
 * Las marcas del Turno en curso, en `performance.now()` del cliente. En manos libres
 * no hay soltar: se toma el fin del Turno que decide el servidor, así que las latencias
 * no cuentan la espera de Smart Turn.
 */
type Marcas = { soltar?: number; aviso?: number; audio?: number };

let siguienteId = 0;

/** Funde el último Turno del usuario con el anterior; `alUnir` recibe el id del que queda. */
function unirAlTurnoAnterior(registro: Entrada[], alUnir: (id: number) => void): Entrada[] {
  const usuario = registro.flatMap((e, i) => (e.quien === "usuario" ? [i] : []));
  if (usuario.length < 2) return registro;
  const [anterior, ultimo] = [registro[usuario.at(-2)!], registro[usuario.at(-1)!]];
  const unido = { ...anterior, unido: [...(anterior.unido ?? []), ultimo.texto, ...(ultimo.unido ?? [])], latencias: ultimo.latencias };
  alUnir(unido.id);
  return registro.filter((e) => e !== ultimo).map((e) => (e === anterior ? unido : e));
}

export function useAsistente() {
  const cliente = usePipecatClient();
  const medidor = useMemo(() => new Medidor(), []);
  const altavoz = useMemo(() => new Altavoz(), []);
  const [conexion, setConexion] = useState<Conexion>("desconectado");
  /** Otro dispositivo es el Dispositivo activo: este no se reconecta solo, hasta que lo toquen. */
  const [enOtroDispositivo, setEnOtroDispositivo] = useState(false);
  /** El backend ya atiende mensajes del cliente (`bot-ready`). */
  const [listo, setListo] = useState(false);
  const [modo, setModo] = useState<Modo>(() =>
    localStorage.getItem(CLAVE_DEL_MODO) === "manos_libres" ? "manos_libres" : "push_to_talk",
  );
  const [servidor, setServidor] = useState<MensajeDeEstado | null>(null);
  const [pulsado, setPulsado] = useState(false);
  const [transcribiendo, setTranscribiendo] = useState(false);
  const [registro, setRegistro] = useState<Entrada[]>([]);
  const [tachado, setTachado] = useState(false);
  /** El navegador aún no deja sonar la voz: falta un gesto del usuario en la página. */
  const [audioBloqueado, setAudioBloqueado] = useState(false);
  /** El servidor decide si la voz oída mientras habla el asistente es una Interrupción. */
  const [decidiendo, setDecidiendo] = useState(false);
  const tachadoHasta = useRef<number | undefined>(undefined);
  const pulsadoRef = useRef(false);
  const conectandoRef = useRef(false);
  const marcas = useRef<Marcas>({});
  const estadoAnterior = useRef<string | undefined>(undefined);
  const modoRef = useRef(modo);
  modoRef.current = modo;
  const usuarioActual = useRef<number | null>(null);
  const asistenteActual = useRef<number | null>(null);

  const actualizar = useCallback((id: number | null, cambio: (e: Entrada) => Entrada) => {
    if (id === null) return;
    setRegistro((r) => r.map((e) => (e.id === id ? cambio(e) : e)));
  }, []);

  /** La palabra del estado se tacha un momento: el asistente ha sido interrumpido. */
  const tachar = useCallback(() => {
    setTachado(true);
    clearTimeout(tachadoHasta.current);
    tachadoHasta.current = window.setTimeout(() => setTachado(false), TACHADO_MS);
  }, []);

  /** Apunta una latencia en la última respuesta del asistente, la que sonaba. */
  const apuntarEnLaRespuesta = useCallback((latencias: Latencias) => {
    setRegistro((r) => {
      const respuesta = [...r].reverse().find((e) => e.quien === "asistente");
      return r.map((e) => (e === respuesta ? { ...e, latencias: { ...e.latencias, ...latencias } } : e));
    });
  }, []);

  const anotar = useCallback((entrada: Omit<Entrada, "id">) => {
    const id = ++siguienteId;
    setRegistro((r) => [...r, { ...entrada, id }]);
    return id;
  }, []);

  /** La respuesta empieza a sonar: se apunta una vez por Turno, en la entrada del asistente. */
  const apuntarRespuesta = useCallback(
    (instante: number, porAviso: boolean) => {
      const { soltar } = marcas.current;
      if (soltar === undefined) return;
      const respuesta = (instante - soltar) / 1000;
      actualizar(asistenteActual.current, (e) =>
        e.latencias.respuesta !== undefined ? e : { ...e, latencias: { ...e.latencias, respuesta, respuestaPorAviso: porAviso } },
      );
    },
    [actualizar],
  );

  useEffect(() => {
    altavoz.alCambiarBloqueo = setAudioBloqueado;
  }, [altavoz]);

  /** El navegador solo deja sonar el audio tras un gesto: vale cualquiera en la página. */
  const activarAudio = useCallback(() => {
    altavoz.reanudar();
    medidor.reanudar();
  }, [altavoz, medidor]);

  // La app se conecta sola al abrirse: en manos libres nadie pulsa, y sin este
  // gesto la primera respuesta no sonaría.
  useEffect(() => {
    window.addEventListener("pointerdown", activarAudio, true);
    window.addEventListener("keydown", activarAudio, true);
    return () => {
      window.removeEventListener("pointerdown", activarAudio, true);
      window.removeEventListener("keydown", activarAudio, true);
    };
  }, [activarAudio]);

  // La voz se calla en local: el registro apunta cuánto tardó, en la respuesta cortada.
  useEffect(() => {
    altavoz.alCallarse = (milisegundos) => apuntarEnLaRespuesta({ silencio: milisegundos / 1000 });
  }, [altavoz, apuntarEnLaRespuesta]);

  useEffect(() => {
    medidor.alEmpezarAOirse = (instante) => {
      if (marcas.current.soltar === undefined || marcas.current.audio !== undefined) return;
      marcas.current.audio = instante;
      apuntarRespuesta(instante, false);
    };
  }, [medidor, apuntarRespuesta]);

  const conectar = useCallback(async () => {
    if (!cliente || conectandoRef.current) return;
    conectandoRef.current = true;
    // Conectarse es tomar la conversación: este pasa a ser el Dispositivo activo.
    setEnOtroDispositivo(false);
    setConexion("conectando");
    try {
      await cliente.connect({ webrtcRequestParams: { endpoint: OFERTA } });
      const micro = cliente.tracks().local.audio;
      await micro?.applyConstraints(PROCESADO_DEL_MICRO);
      if (micro) medidor.escuchar("micro", micro);
    } catch (error) {
      console.error("No se pudo conectar", error);
      setConexion("desconectado");
    } finally {
      conectandoRef.current = false;
    }
  }, [cliente, medidor]);

  // El backend aplica el Modo en el acto, sin reconectar; cada conexión nueva empieza en push-to-talk.
  useEffect(() => {
    localStorage.setItem(CLAVE_DEL_MODO, modo);
    if (cliente && listo) cliente.sendClientMessage("modo", { modo });
  }, [cliente, listo, modo]);

  const cambiarModo = useCallback(() => {
    if (pulsadoRef.current) return;
    activarAudio();
    setModo((m) => (m === "manos_libres" ? "push_to_talk" : "manos_libres"));
  }, [activarAudio]);

  // Abrir la app es conectarse: si el asistente estaba Dormido, Despierta.
  useEffect(() => {
    void conectar();
  }, [conectar]);

  useEffect(() => () => medidor.cerrar(), [medidor]);
  useEffect(() => () => altavoz.cerrar(), [altavoz]);

  useRTVIClientEvent(RTVIEvent.Connected, () => setConexion("conectado"));
  useRTVIClientEvent(RTVIEvent.BotReady, () => setListo(true));
  useRTVIClientEvent(RTVIEvent.Disconnected, () => {
    setConexion("desconectado");
    setListo(false);
    estadoAnterior.current = undefined;
    setServidor(null);
    setTranscribiendo(false);
    setDecidiendo(false);
  });
  useRTVIClientEvent(RTVIEvent.TrackStarted, (pista: MediaStreamTrack, participante?: Participant) => {
    if (pista.kind !== "audio" || participante?.local) return;
    altavoz.reproducir(pista);
    medidor.escuchar("voz", pista);
  });
  useRTVIClientEvent(RTVIEvent.ServerMessage, (datos: MensajeDelServidor) => {
    if (datos?.tipo === "otro_dispositivo") {
      setEnOtroDispositivo(true);
      return;
    }
    if (datos?.tipo === "vaciar_reproduccion") {
      // La tecla global abre un Turno nuevo: lo que llegue ya no es del anterior.
      interrumpirEnLocal(performance.now());
      marcas.current = {};
      usuarioActual.current = asistenteActual.current = null;
      return;
    }
    if (datos?.tipo === "corte") {
      // La app mostraba las frases según se generaban: se quedan solo las dichas.
      setRegistro((r) => {
        const ultima = r[r.length - 1];
        if (ultima?.quien !== "asistente") return r;
        return datos.texto ? [...r.slice(0, -1), { ...ultima, texto: datos.texto }] : r.slice(0, -1);
      });
      return;
    }
    if (datos?.tipo === "union") {
      setRegistro((r) => unirAlTurnoAnterior(r, (id) => (usuarioActual.current = id)));
      return;
    }
    if (datos?.tipo === "posible_interrupcion") {
      altavoz.atenuar(datos.ganancia);
      setDecidiendo(true);
      const { inicioDeVoz } = medidor;
      if (inicioDeVoz !== undefined) apuntarEnLaRespuesta({ bajada: (performance.now() - inicioDeVoz) / 1000 });
      return;
    }
    if (datos?.tipo === "recuperar_volumen") {
      altavoz.recuperar();
      setDecidiendo(false);
      const { ultimaVoz } = medidor;
      if (ultimaVoz !== undefined) apuntarEnLaRespuesta({ recuperacion: (performance.now() - ultimaVoz) / 1000 });
      return;
    }
    if (datos?.tipo !== "estado") return;
    const anterior = estadoAnterior.current;
    estadoAnterior.current = datos.estado;
    setServidor(datos);
    // Se ha decidido: o era una Interrupción (escuchando) o el asistente ha acabado.
    if (datos.estado !== "hablando") setDecidiendo(false);
    if (modoRef.current === "manos_libres") {
      // Sin pulsar ni soltar: el Turno empieza al oír la voz y acaba al decidirlo el servidor.
      if (datos.estado === "escuchando" && anterior !== "escuchando") {
        // Hablar encima es una Interrupción, como pulsar.
        if (anterior === "hablando" || anterior === "pensando") tachar();
        marcas.current = {};
        usuarioActual.current = asistenteActual.current = null;
      } else if (anterior === "escuchando" && datos.estado === "pensando") {
        marcas.current = { soltar: performance.now() };
      }
    }
    if (datos.estado !== "escuchando" && datos.estado !== "pensando" && datos.estado !== "hablando") {
      // Fin del Turno (o pulsar y soltar sin decir nada): no hay más que esperar.
      setTranscribiendo(false);
      if (marcas.current.audio === undefined && marcas.current.aviso !== undefined) {
        apuntarRespuesta(marcas.current.aviso, true);
      }
      marcas.current = {};
      usuarioActual.current = asistenteActual.current = null;
    }
  });
  useRTVIClientEvent(RTVIEvent.UserTranscript, (datos: TranscriptData) => {
    if (!datos.final) return;
    const ahora = performance.now();
    const { soltar } = marcas.current;
    const transcripcion = soltar === undefined ? undefined : (ahora - soltar) / 1000;
    setTranscribiendo(false);
    if (usuarioActual.current !== null) {
      actualizar(usuarioActual.current, (e) => ({ ...e, texto: `${e.texto} ${datos.text}` }));
    } else {
      usuarioActual.current = anotar({ quien: "usuario", hora: new Date(), texto: datos.text, latencias: { transcripcion } });
    }
  });
  useRTVIClientEvent(RTVIEvent.BotOutput, (datos: BotOutputData) => {
    // Cada frase llega dos veces: al generarse («new») y al terminar de sonar («completed»).
    if (datos.output_type !== "sentence" || datos.spoken_status === "completed") return;
    if (asistenteActual.current !== null) {
      actualizar(asistenteActual.current, (e) => ({ ...e, texto: `${e.texto} ${datos.text}` }));
    } else {
      asistenteActual.current = anotar({ quien: "asistente", hora: new Date(), texto: datos.text, latencias: {} });
      // Si el audio sonó antes de que llegara el texto, se apunta ahora.
      if (marcas.current.audio !== undefined) apuntarRespuesta(marcas.current.audio, false);
    }
  });
  useRTVIClientEvent(RTVIEvent.BotStartedSpeaking, () => {
    altavoz.empiezaLaVoz();
    // Por si la voz no se oye (un TTS falso manda silencio): la llegada del aviso.
    marcas.current.aviso ??= performance.now();
  });
  useRTVIClientEvent(RTVIEvent.BotStoppedSpeaking, () => altavoz.finDeLaVoz());

  /**
   * Interrumpir empieza en el cliente: la voz se calla en el acto, sin esperar a que
   * el servidor descarte lo que no llegó a decirse. `instante` es el del gesto.
   */
  const interrumpirEnLocal = useCallback(
    (instante: number) => {
      const estado = servidor?.estado;
      altavoz.reanudar();
      altavoz.callar(instante, estado === "hablando");
      if (estado === "hablando" || estado === "pensando") tachar();
    },
    [altavoz, servidor, tachar],
  );

  const pulsar = useCallback((instante = performance.now()) => {
    if (!cliente || conexion !== "conectado" || pulsadoRef.current) return;
    medidor.reanudar();
    interrumpirEnLocal(instante);
    pulsadoRef.current = true;
    setPulsado(true);
    marcas.current = {};
    usuarioActual.current = asistenteActual.current = null;
    cliente.sendClientMessage("pulsar");
  }, [cliente, conexion, medidor, interrumpirEnLocal]);

  /** Callar: la misma Interrupción que pulsar, sin Turno del usuario. */
  const callar = useCallback(
    (instante = performance.now()) => {
      if (!cliente || conexion !== "conectado") return;
      interrumpirEnLocal(instante);
      cliente.sendClientMessage("callar");
    },
    [cliente, conexion, interrumpirEnLocal],
  );

  const soltar = useCallback(() => {
    if (!cliente || !pulsadoRef.current) return;
    pulsadoRef.current = false;
    setPulsado(false);
    marcas.current = { soltar: performance.now() };
    if (servidor?.estado === "reposo" || servidor?.estado === "escuchando" || servidor?.estado === "hablando" || servidor?.estado === "pensando") {
      setTranscribiendo(true);
    }
    cliente.sendClientMessage("soltar");
  }, [cliente, servidor]);

  /** En manos libres no se pulsa para hablar, pero pulsar estando Dormido sigue despertándolo. */
  const despertar = useCallback(() => {
    if (!cliente || !listo) return;
    cliente.sendClientMessage("pulsar");
    cliente.sendClientMessage("soltar");
  }, [cliente, listo]);

  const dormir = useCallback(() => void fetch("/api/dormir", { method: "POST" }), []);
  const reintentar = useCallback(() => void fetch("/api/reintentar", { method: "POST" }), []);

  let visual: Visual = conexion === "conectado" ? "conectando" : conexion;
  if (conexion === "conectado" && servidor && VISUALES.has(servidor.estado)) visual = servidor.estado as Visual;
  if (visual === "hablando" && decidiendo) visual = "interrupcion_falsa";
  if (enOtroDispositivo) visual = "otro_dispositivo";

  return {
    conexion,
    listo,
    modo,
    cambiarModo,
    visual,
    audioBloqueado,
    motivo: servidor?.motivo,
    pulsado,
    transcribiendo,
    tachado,
    registro,
    medidor,
    conectar,
    pulsar,
    soltar,
    callar,
    despertar,
    dormir,
    reintentar,
  };
}
