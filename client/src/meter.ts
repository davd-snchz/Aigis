/**
 * The level of the mic and of the assistant's voice, measured in the browser itself.
 *
 * It gives the amplitude the indicator and the wave draw, and the instant the
 * assistant's voice starts to play: the mark with which the client measures the
 * Response latency with its own clock. For the mic it also gives when the user
 * starts and stops speaking, to measure the False interruption.
 */

export type Source = "mic" | "voice";

/** RMS above which the assistant's voice is considered to be playing. */
const SOUND_THRESHOLD = 0.005;

/** Mic RMS above which the user is considered to be speaking (or coughing). */
const VOICE_THRESHOLD = 0.02;

/** Mic silence after which the next voice counts as a new start. */
const PAUSE_BETWEEN_VOICES_MS = 200;

export class Meter {
  private context: AudioContext | null = null;
  private analysers = new Map<Source, AnalyserNode>();
  private levels: Record<Source, number> = { mic: 0, voice: 0 };
  private samples = new Float32Array(1024);
  private playing = false;
  private loop = 0;

  /**
   * From the mic, in `performance.now()`: when the last voice started and when it was
   * last heard. They are the marks with which the False interruption is measured.
   */
  voiceStart: number | undefined;
  lastVoice: number | undefined;

  /** Called when the assistant's voice goes from silence to playing, with `performance.now()`. */
  onStartHeard: ((instant: number) => void) | null = null;

  /** The browser only lets audio start after a gesture: called on press. */
  resume(): void {
    void this.ensureContext().resume();
  }

  listen(source: Source, track: MediaStreamTrack): void {
    const context = this.ensureContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = this.samples.length;
    context.createMediaStreamSource(new MediaStream([track])).connect(analyser);
    this.analysers.set(source, analyser);
  }

  /** Smoothed level from 0 to 1. */
  level(source: Source): number {
    return this.levels[source];
  }

  private ensureContext(): AudioContext {
    if (!this.context) {
      this.context = new AudioContext();
      this.loop = requestAnimationFrame(this.measure);
    }
    return this.context;
  }

  private measure = () => {
    for (const [source, analyser] of this.analysers) {
      analyser.getFloatTimeDomainData(this.samples);
      let sum = 0;
      for (const s of this.samples) sum += s * s;
      const rms = Math.sqrt(sum / this.samples.length);
      const target = Math.min(1, rms * 6);
      const previous = this.levels[source];
      this.levels[source] = previous + (target - previous) * (target > previous ? 0.5 : 0.15);
      if (source === "mic" && rms > VOICE_THRESHOLD) {
        const now = performance.now();
        if (this.lastVoice === undefined || now - this.lastVoice > PAUSE_BETWEEN_VOICES_MS) this.voiceStart = now;
        this.lastVoice = now;
      }
      if (source === "voice") {
        const sounds = rms > SOUND_THRESHOLD;
        if (sounds && !this.playing) this.onStartHeard?.(performance.now());
        this.playing = sounds;
      }
    }
    this.loop = requestAnimationFrame(this.measure);
  };

  /** Releases the audio. It can be used again afterwards (StrictMode's double mount does). */
  close(): void {
    cancelAnimationFrame(this.loop);
    void this.context?.close();
    this.context = null;
    this.analysers.clear();
  }
}
