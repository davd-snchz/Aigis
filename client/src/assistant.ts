import { RTVIEvent, type BotOutputData, type Participant, type TranscriptData } from "@pipecat-ai/client-js";
import { usePipecatClient, useRTVIClientEvent } from "@pipecat-ai/client-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Meter } from "./meter";
import { Speaker } from "./speaker";

/** The backend's WebRTC signalling, on the same origin (in development, through Vite's proxy). */
const OFFER = "/api/offer";

/**
 * The mic with the browser's processing: the VAD, the turn and the STT run on the
 * server, which receives the voice already clean (ADR 0001).
 */
const MIC_PROCESSING: MediaTrackConstraints = {
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
};

export type Connection = "disconnected" | "connecting" | "connected";

/** The Listening mode. It is remembered between visits and told to the backend on connecting and on changing it. */
export type Mode = "push_to_talk" | "hands_free";

const MODE_KEY = "mode";

/** What the backend sends in a `server-message` with the assistant's state. */
type StateMessage = { type: "state"; state: string; reason?: string };

/**
 * The backend's other `server-message`s (their shape is in `src/eclipse/protocol.py`):
 * the assistant's interrupted Turn as it is left (what was said and «—», or empty if
 * nothing got said), the Turn merge and, in hands-free, the possible Interruption
 * (lower the voice to `gain`) and the notice that it was false (restore the volume).
 */
type ServerMessage =
  | StateMessage
  | { type: "cut"; text: string }
  | { type: "merge"; text: string }
  | { type: "possible_interruption"; gain: number }
  | { type: "restore_volume" }
  /** Another device has taken the conversation: the backend closes this connection. */
  | { type: "other_device" }
  /** The push-to-talk global key was pressed: the voice goes quiet here, as when pressing in the app. */
  | { type: "flush_playback" };

/** What the indicator and the state word show. */
export type Visual =
  | "disconnected"
  | "other_device"
  | "connecting"
  | "asleep"
  | "waking"
  | "fault"
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "false_interruption";

const SERVER_VISUALS = new Set<string>(["asleep", "waking", "fault", "idle", "listening", "thinking", "speaking"]);

/**
 * A Turn's latencies, measured with the client's own clock: from the release until
 * the transcript arrives and until the response starts to play. Marks from two
 * machines are never subtracted.
 */
export type Latencies = {
  transcript?: number;
  response?: number;
  /** The response was measured when the notice that the assistant speaks arrived, not on the audio. */
  responseByNotice?: boolean;
  /** From the gesture to interrupt (press or Hush) until the voice is silent. */
  silence?: number;
  /** Hands-free: from the mic hearing voice until the assistant's voice goes down. */
  lowering?: number;
  /** False interruption: from the mic no longer hearing voice until the assistant's voice gets its volume back. */
  recovery?: number;
};

export type Entry = {
  id: number;
  who: "user" | "assistant";
  time: Date;
  text: string;
  /** What was merged into it afterwards (Turn merge): shown after a «+». */
  merged?: string[];
  latencies: Latencies;
};

/** How long the state word stays struck through after an Interruption. */
const STRIKE_MS = 1500;

/**
 * The marks of the Turn in progress, in the client's `performance.now()`. In
 * hands-free there is no release: the end of the Turn the server decides is used,
 * so the latencies don't count Smart Turn's wait.
 */
type Marks = { release?: number; notice?: number; audio?: number };

let nextId = 0;

/** Merges the user's last Turn into the previous one; `onMerge` receives the id of the one left. */
function mergeIntoPreviousTurn(log: Entry[], onMerge: (id: number) => void): Entry[] {
  const user = log.flatMap((e, i) => (e.who === "user" ? [i] : []));
  if (user.length < 2) return log;
  const [previous, last] = [log[user.at(-2)!], log[user.at(-1)!]];
  const merged = { ...previous, merged: [...(previous.merged ?? []), last.text, ...(last.merged ?? [])], latencies: last.latencies };
  onMerge(merged.id);
  return log.filter((e) => e !== last).map((e) => (e === previous ? merged : e));
}

export function useAssistant() {
  const client = usePipecatClient();
  const meter = useMemo(() => new Meter(), []);
  const speaker = useMemo(() => new Speaker(), []);
  const [connection, setConnection] = useState<Connection>("disconnected");
  /** Another device is the Active device: this one doesn't reconnect on its own until it is touched. */
  const [onOtherDevice, setOnOtherDevice] = useState(false);
  /** The backend already handles the client's messages (`bot-ready`). */
  const [ready, setReady] = useState(false);
  const [mode, setMode] = useState<Mode>(() =>
    localStorage.getItem(MODE_KEY) === "hands_free" ? "hands_free" : "push_to_talk",
  );
  const [server, setServer] = useState<StateMessage | null>(null);
  const [pressed, setPressed] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [log, setLog] = useState<Entry[]>([]);
  const [struck, setStruck] = useState(false);
  /** The browser doesn't let the voice play yet: a user gesture on the page is missing. */
  const [audioBlocked, setAudioBlocked] = useState(false);
  /** The server is deciding whether the voice heard while the assistant speaks is an Interruption. */
  const [deciding, setDeciding] = useState(false);
  const strikeUntil = useRef<number | undefined>(undefined);
  const pressedRef = useRef(false);
  const connectingRef = useRef(false);
  const marks = useRef<Marks>({});
  const previousState = useRef<string | undefined>(undefined);
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const currentUser = useRef<number | null>(null);
  const currentAssistant = useRef<number | null>(null);

  const update = useCallback((id: number | null, change: (e: Entry) => Entry) => {
    if (id === null) return;
    setLog((l) => l.map((e) => (e.id === id ? change(e) : e)));
  }, []);

  /** The state word is struck through for a moment: the assistant has been interrupted. */
  const strike = useCallback(() => {
    setStruck(true);
    clearTimeout(strikeUntil.current);
    strikeUntil.current = window.setTimeout(() => setStruck(false), STRIKE_MS);
  }, []);

  /** Writes down a latency on the assistant's last response, the one that was playing. */
  const noteOnTheResponse = useCallback((latencies: Latencies) => {
    setLog((l) => {
      const response = [...l].reverse().find((e) => e.who === "assistant");
      return l.map((e) => (e === response ? { ...e, latencies: { ...e.latencies, ...latencies } } : e));
    });
  }, []);

  const append = useCallback((entry: Omit<Entry, "id">) => {
    const id = ++nextId;
    setLog((l) => [...l, { ...entry, id }]);
    return id;
  }, []);

  /** The response starts to play: written down once per Turn, on the assistant's entry. */
  const noteResponse = useCallback(
    (instant: number, byNotice: boolean) => {
      const { release } = marks.current;
      if (release === undefined) return;
      const response = (instant - release) / 1000;
      update(currentAssistant.current, (e) =>
        e.latencies.response !== undefined ? e : { ...e, latencies: { ...e.latencies, response, responseByNotice: byNotice } },
      );
    },
    [update],
  );

  useEffect(() => {
    speaker.onBlockedChange = setAudioBlocked;
  }, [speaker]);

  /** The browser only lets audio play after a gesture: any gesture on the page will do. */
  const enableAudio = useCallback(() => {
    speaker.resume();
    meter.resume();
  }, [speaker, meter]);

  // The app connects on its own when opened: in hands-free nobody presses, and
  // without this gesture the first response wouldn't play.
  useEffect(() => {
    window.addEventListener("pointerdown", enableAudio, true);
    window.addEventListener("keydown", enableAudio, true);
    return () => {
      window.removeEventListener("pointerdown", enableAudio, true);
      window.removeEventListener("keydown", enableAudio, true);
    };
  }, [enableAudio]);

  // The voice goes quiet locally: the log writes down how long it took, on the cut response.
  useEffect(() => {
    speaker.onSilenced = (milliseconds) => noteOnTheResponse({ silence: milliseconds / 1000 });
  }, [speaker, noteOnTheResponse]);

  useEffect(() => {
    meter.onStartHeard = (instant) => {
      if (marks.current.release === undefined || marks.current.audio !== undefined) return;
      marks.current.audio = instant;
      noteResponse(instant, false);
    };
  }, [meter, noteResponse]);

  const connect = useCallback(async () => {
    if (!client || connectingRef.current) return;
    connectingRef.current = true;
    // Connecting is taking the conversation: this one becomes the Active device.
    setOnOtherDevice(false);
    setConnection("connecting");
    try {
      await client.connect({ webrtcRequestParams: { endpoint: OFFER } });
      const mic = client.tracks().local.audio;
      await mic?.applyConstraints(MIC_PROCESSING);
      if (mic) meter.listen("mic", mic);
    } catch (error) {
      console.error("No se pudo conectar", error);
      setConnection("disconnected");
    } finally {
      connectingRef.current = false;
    }
  }, [client, meter]);

  // The backend applies the Mode on the spot, without reconnecting; every new connection starts in push-to-talk.
  useEffect(() => {
    localStorage.setItem(MODE_KEY, mode);
    if (client && ready) client.sendClientMessage("mode", { mode });
  }, [client, ready, mode]);

  const toggleMode = useCallback(() => {
    if (pressedRef.current) return;
    enableAudio();
    setMode((m) => (m === "hands_free" ? "push_to_talk" : "hands_free"));
  }, [enableAudio]);

  // Opening the app is connecting: if the assistant was Asleep, it Wakes.
  useEffect(() => {
    void connect();
  }, [connect]);

  useEffect(() => () => meter.close(), [meter]);
  useEffect(() => () => speaker.close(), [speaker]);

  useRTVIClientEvent(RTVIEvent.Connected, () => setConnection("connected"));
  useRTVIClientEvent(RTVIEvent.BotReady, () => setReady(true));
  useRTVIClientEvent(RTVIEvent.Disconnected, () => {
    setConnection("disconnected");
    setReady(false);
    previousState.current = undefined;
    setServer(null);
    setTranscribing(false);
    setDeciding(false);
  });
  useRTVIClientEvent(RTVIEvent.TrackStarted, (track: MediaStreamTrack, participant?: Participant) => {
    if (track.kind !== "audio" || participant?.local) return;
    speaker.play(track);
    meter.listen("voice", track);
  });
  useRTVIClientEvent(RTVIEvent.ServerMessage, (data: ServerMessage) => {
    if (data?.type === "other_device") {
      setOnOtherDevice(true);
      return;
    }
    if (data?.type === "flush_playback") {
      // The global key opens a new Turn: whatever arrives no longer belongs to the previous one.
      interruptLocally(performance.now());
      marks.current = {};
      currentUser.current = currentAssistant.current = null;
      return;
    }
    if (data?.type === "cut") {
      // The app showed the sentences as they were generated: only those said are kept.
      setLog((l) => {
        const last = l[l.length - 1];
        if (last?.who !== "assistant") return l;
        return data.text ? [...l.slice(0, -1), { ...last, text: data.text }] : l.slice(0, -1);
      });
      return;
    }
    if (data?.type === "merge") {
      setLog((l) => mergeIntoPreviousTurn(l, (id) => (currentUser.current = id)));
      return;
    }
    if (data?.type === "possible_interruption") {
      speaker.lower(data.gain);
      setDeciding(true);
      const { voiceStart } = meter;
      if (voiceStart !== undefined) noteOnTheResponse({ lowering: (performance.now() - voiceStart) / 1000 });
      return;
    }
    if (data?.type === "restore_volume") {
      speaker.restore();
      setDeciding(false);
      const { lastVoice } = meter;
      if (lastVoice !== undefined) noteOnTheResponse({ recovery: (performance.now() - lastVoice) / 1000 });
      return;
    }
    if (data?.type !== "state") return;
    const previous = previousState.current;
    previousState.current = data.state;
    setServer(data);
    // It has been decided: either it was an Interruption (listening) or the assistant has finished.
    if (data.state !== "speaking") setDeciding(false);
    if (modeRef.current === "hands_free") {
      // Without press or release: the Turn starts on hearing the voice and ends when the server decides.
      if (data.state === "listening" && previous !== "listening") {
        // Speaking over it is an Interruption, like pressing.
        if (previous === "speaking" || previous === "thinking") strike();
        marks.current = {};
        currentUser.current = currentAssistant.current = null;
      } else if (previous === "listening" && data.state === "thinking") {
        marks.current = { release: performance.now() };
      }
    }
    if (data.state !== "listening" && data.state !== "thinking" && data.state !== "speaking") {
      // End of the Turn (or press and release without saying anything): nothing more to wait for.
      setTranscribing(false);
      if (marks.current.audio === undefined && marks.current.notice !== undefined) {
        noteResponse(marks.current.notice, true);
      }
      marks.current = {};
      currentUser.current = currentAssistant.current = null;
    }
  });
  useRTVIClientEvent(RTVIEvent.UserTranscript, (data: TranscriptData) => {
    if (!data.final) return;
    const now = performance.now();
    const { release } = marks.current;
    const transcript = release === undefined ? undefined : (now - release) / 1000;
    setTranscribing(false);
    if (currentUser.current !== null) {
      update(currentUser.current, (e) => ({ ...e, text: `${e.text} ${data.text}` }));
    } else {
      currentUser.current = append({ who: "user", time: new Date(), text: data.text, latencies: { transcript } });
    }
  });
  useRTVIClientEvent(RTVIEvent.BotOutput, (data: BotOutputData) => {
    // Each sentence arrives twice: when generated («new») and when it finishes playing («completed»).
    if (data.output_type !== "sentence" || data.spoken_status === "completed") return;
    if (currentAssistant.current !== null) {
      update(currentAssistant.current, (e) => ({ ...e, text: `${e.text} ${data.text}` }));
    } else {
      currentAssistant.current = append({ who: "assistant", time: new Date(), text: data.text, latencies: {} });
      // If the audio played before the text arrived, it is written down now.
      if (marks.current.audio !== undefined) noteResponse(marks.current.audio, false);
    }
  });
  useRTVIClientEvent(RTVIEvent.BotStartedSpeaking, () => {
    speaker.voiceStarted();
    // In case the voice can't be heard (a fake TTS sends silence): when the notice arrives.
    marks.current.notice ??= performance.now();
  });
  useRTVIClientEvent(RTVIEvent.BotStoppedSpeaking, () => speaker.voiceEnded());

  /**
   * Interrupting starts on the client: the voice goes quiet on the spot, without
   * waiting for the server to discard what did not get said. `instant` is the gesture's.
   */
  const interruptLocally = useCallback(
    (instant: number) => {
      const state = server?.state;
      speaker.resume();
      speaker.silence(instant, state === "speaking");
      if (state === "speaking" || state === "thinking") strike();
    },
    [speaker, server, strike],
  );

  const press = useCallback((instant = performance.now()) => {
    if (!client || connection !== "connected" || pressedRef.current) return;
    meter.resume();
    interruptLocally(instant);
    pressedRef.current = true;
    setPressed(true);
    marks.current = {};
    currentUser.current = currentAssistant.current = null;
    client.sendClientMessage("press");
  }, [client, connection, meter, interruptLocally]);

  /** Hush: the same Interruption as press, without a user Turn. */
  const hush = useCallback(
    (instant = performance.now()) => {
      if (!client || connection !== "connected") return;
      interruptLocally(instant);
      client.sendClientMessage("hush");
    },
    [client, connection, interruptLocally],
  );

  const release = useCallback(() => {
    if (!client || !pressedRef.current) return;
    pressedRef.current = false;
    setPressed(false);
    marks.current = { release: performance.now() };
    if (server?.state === "idle" || server?.state === "listening" || server?.state === "speaking" || server?.state === "thinking") {
      setTranscribing(true);
    }
    client.sendClientMessage("release");
  }, [client, server]);

  /** In hands-free nobody presses to talk, but pressing while Asleep still Wakes it. */
  const wake = useCallback(() => {
    if (!client || !ready) return;
    client.sendClientMessage("press");
    client.sendClientMessage("release");
  }, [client, ready]);

  const sleep = useCallback(() => void fetch("/api/sleep", { method: "POST" }), []);
  const retry = useCallback(() => void fetch("/api/retry", { method: "POST" }), []);

  let visual: Visual = connection === "connected" ? "connecting" : connection;
  if (connection === "connected" && server && SERVER_VISUALS.has(server.state)) visual = server.state as Visual;
  if (visual === "speaking" && deciding) visual = "false_interruption";
  if (onOtherDevice) visual = "other_device";

  return {
    connection,
    ready,
    mode,
    toggleMode,
    visual,
    audioBlocked,
    reason: server?.reason,
    pressed,
    transcribing,
    struck,
    log,
    meter,
    connect,
    press,
    release,
    hush,
    wake,
    sleep,
    retry,
  };
}
