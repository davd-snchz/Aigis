/**
 * Reproduce la voz del asistente y la calla en local, sin esperar al servidor.
 *
 * Al interrumpir (pulsar o Callar), lo que ya va de camino por la red y el jitter
 * buffer sonaría unos cientos de ms más: el altavoz baja la ganancia a cero en el
 * acto y no la recupera hasta que empieza la respuesta siguiente. El servidor, por
 * su parte, descarta lo que no llegó a decirse.
 *
 * La voz pasa por Web Audio (pista → ganancia → salida) para que callar sea
 * inmediato y medible: un analizador detrás de la ganancia dice cuándo la salida
 * queda en silencio, con el reloj del propio cliente.
 */

/** RMS por debajo del cual la salida se da por callada. */
const UMBRAL_DE_SILENCIO = 0.005;

export class Altavoz {
  private contexto: AudioContext | null = null;
  private ganancia: GainNode | null = null;
  private analizador: AnalyserNode | null = null;
  private elemento: HTMLAudioElement | null = null;
  private muestras = new Float32Array(512);
  private callado = false;
  private esperandoFin = false;
  private vigilancia = 0;

  /** Se llama al quedar la salida en silencio tras callar, con los ms desde el gesto. */
  alCallarse: ((milisegundos: number) => void) | null = null;

  reproducir(pista: MediaStreamTrack): void {
    const contexto = this.asegurarContexto();
    const flujo = new MediaStream([pista]);
    // Chromium no pasa el audio de una pista WebRTC remota a Web Audio si no la
    // reproduce también un elemento de audio; va silenciado, suena por la ganancia.
    this.elemento?.remove();
    this.elemento = document.createElement("audio");
    this.elemento.muted = true;
    this.elemento.srcObject = flujo;
    void this.elemento.play().catch(() => undefined);
    contexto.createMediaStreamSource(flujo).connect(this.ganancia!);
  }

  /** El navegador solo deja arrancar el audio tras un gesto: se llama al pulsar y al callar. */
  reanudar(): void {
    void this.asegurarContexto().resume();
  }

  /**
   * Calla la voz ya. `desde` es el instante del gesto (`performance.now()`); `hablando`,
   * si el asistente estaba hablando: entonces hay que esperar a que el servidor diga
   * que ha parado antes de dejar sonar la respuesta siguiente.
   */
  callar(desde: number, hablando: boolean): void {
    const contexto = this.asegurarContexto();
    this.ganancia!.gain.setValueAtTime(0, contexto.currentTime);
    this.callado = true;
    this.esperandoFin ||= hablando;
    if (this.nivel() > UMBRAL_DE_SILENCIO) this.vigilarSilencio(desde);
  }

  /** El servidor avisa de que el asistente ha dejado de hablar. */
  finDeLaVoz(): void {
    this.esperandoFin = false;
  }

  /** El servidor avisa de que el asistente empieza a hablar: si es la respuesta siguiente, suena. */
  empiezaLaVoz(): void {
    if (!this.callado || this.esperandoFin) return;
    this.callado = false;
    const contexto = this.asegurarContexto();
    this.ganancia!.gain.setValueAtTime(1, contexto.currentTime);
  }

  cerrar(): void {
    cancelAnimationFrame(this.vigilancia);
    this.elemento?.remove();
    this.elemento = null;
    void this.contexto?.close();
    this.contexto = this.ganancia = this.analizador = null;
  }

  private vigilarSilencio(desde: number): void {
    cancelAnimationFrame(this.vigilancia);
    const comprobar = () => {
      if (this.nivel() <= UMBRAL_DE_SILENCIO) {
        this.alCallarse?.(performance.now() - desde);
        return;
      }
      this.vigilancia = requestAnimationFrame(comprobar);
    };
    this.vigilancia = requestAnimationFrame(comprobar);
  }

  private nivel(): number {
    if (!this.analizador) return 0;
    this.analizador.getFloatTimeDomainData(this.muestras);
    let suma = 0;
    for (const m of this.muestras) suma += m * m;
    return Math.sqrt(suma / this.muestras.length);
  }

  private asegurarContexto(): AudioContext {
    if (!this.contexto) {
      this.contexto = new AudioContext();
      this.ganancia = this.contexto.createGain();
      this.analizador = this.contexto.createAnalyser();
      this.analizador.fftSize = this.muestras.length;
      this.ganancia.connect(this.contexto.destination);
      this.ganancia.connect(this.analizador);
    }
    return this.contexto;
  }
}
