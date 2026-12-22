/**
 * Plays the assistant's voice and silences it locally, without waiting for the server.
 *
 * On an Interruption (press or Hush), what is already on its way through the network
 * and the jitter buffer would play a few hundred ms more: the speaker drops the gain
 * to zero on the spot and doesn't restore it until the next response starts. The
 * server, for its part, discards what did not get said.
 *
 * In hands-free, while the server decides whether the user's voice is an Interruption
 * or just a cough (False interruption), the voice goes down without going quiet.
 *
 * The voice goes through Web Audio (track → gain → output) so that silencing is
 * immediate and measurable: an analyser behind the gain says when the output goes
 * silent, with the client's own clock.
 */

/** RMS below which the output is taken as silent. */
const SILENCE_THRESHOLD = 0.005;

export class Speaker {
  private context: AudioContext | null = null;
  private gain: GainNode | null = null;
  private analyser: AnalyserNode | null = null;
  private element: HTMLAudioElement | null = null;
  private samples = new Float32Array(512);
  private silenced = false;
  private lowered = false;
  private awaitingEnd = false;
  private watch = 0;

  /**
   * Called when the browser blocks the audio or lets it play. Without a user gesture on
   * the page, the audio stays blocked: in hands-free the voice wouldn't be heard.
   */
  onBlockedChange: ((blocked: boolean) => void) | null = null;

  /** Called when the output goes silent after silencing, with the ms since the gesture. */
  onSilenced: ((milliseconds: number) => void) | null = null;

  play(track: MediaStreamTrack): void {
    const context = this.ensureContext();
    const stream = new MediaStream([track]);
    // Chromium doesn't pass a remote WebRTC track's audio to Web Audio unless an
    // audio element plays it too; it is muted, and plays through the gain.
    this.element?.remove();
    this.element = document.createElement("audio");
    this.element.muted = true;
    this.element.srcObject = stream;
    void this.element.play().catch(() => undefined);
    context.createMediaStreamSource(stream).connect(this.gain!);
  }

  /** The browser only lets audio start after a gesture: called with any gesture on the page. */
  resume(): void {
    void this.ensureContext().resume();
  }

  /**
   * Silences the voice now. `since` is the gesture's instant (`performance.now()`);
   * `speaking`, whether the assistant was speaking: then it has to wait for the server
   * to say it has stopped before letting the next response play.
   */
  silence(since: number, speaking: boolean): void {
    const context = this.ensureContext();
    this.gain!.gain.setValueAtTime(0, context.currentTime);
    this.silenced = true;
    this.awaitingEnd ||= speaking;
    if (this.level() > SILENCE_THRESHOLD) this.watchSilence(since);
  }

  /**
   * False interruption: the server heard voice while the assistant speaks and doesn't
   * know yet whether it is an Interruption. The voice goes down to `gain` (≈20 %)
   * without going quiet.
   */
  lower(gain: number): void {
    this.lowered = true;
    if (!this.silenced) this.setGain(gain);
  }

  /** The Interruption was false: the voice goes back to its volume. */
  restore(): void {
    if (!this.lowered) return;
    this.lowered = false;
    if (!this.silenced) this.setGain(1);
  }

  /** The server reports that the assistant has stopped speaking. */
  voiceEnded(): void {
    this.awaitingEnd = false;
  }

  /** The server reports that the assistant starts speaking: if it is the next response, it plays. */
  voiceStarted(): void {
    if (this.awaitingEnd) return;
    // A confirmed Interruption doesn't restore the volume: the next response does.
    if (!this.silenced && !this.lowered) return;
    this.silenced = this.lowered = false;
    this.setGain(1);
  }

  private setGain(value: number): void {
    const context = this.ensureContext();
    this.gain!.gain.setValueAtTime(value, context.currentTime);
  }

  close(): void {
    cancelAnimationFrame(this.watch);
    if (this.context) this.context.onstatechange = null;
    this.element?.remove();
    this.element = null;
    void this.context?.close();
    this.context = this.gain = this.analyser = null;
  }

  private watchSilence(since: number): void {
    cancelAnimationFrame(this.watch);
    const check = () => {
      if (this.level() <= SILENCE_THRESHOLD) {
        this.onSilenced?.(performance.now() - since);
        return;
      }
      this.watch = requestAnimationFrame(check);
    };
    this.watch = requestAnimationFrame(check);
  }

  private level(): number {
    if (!this.analyser) return 0;
    this.analyser.getFloatTimeDomainData(this.samples);
    let sum = 0;
    for (const s of this.samples) sum += s * s;
    return Math.sqrt(sum / this.samples.length);
  }

  private ensureContext(): AudioContext {
    if (!this.context) {
      const context = (this.context = new AudioContext());
      context.onstatechange = () => this.onBlockedChange?.(context.state === "suspended");
      this.onBlockedChange?.(context.state === "suspended");
      this.gain = this.context.createGain();
      this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = this.samples.length;
      this.gain.connect(this.context.destination);
      this.gain.connect(this.analyser);
    }
    return this.context;
  }
}
