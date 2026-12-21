/**
 * Nivel del micro y de la voz del asistente, medido en el propio navegador.
 *
 * Da la amplitud que dibujan el indicador y la onda, y el instante en que empieza a
 * sonar la voz del asistente: la marca con la que el cliente mide la Latencia de
 * respuesta con su propio reloj. Del micro da también cuándo empieza y acaba de
 * hablar el usuario, para medir la Interrupción falsa.
 */

export type Fuente = "micro" | "voz";

/** RMS a partir del cual se considera que la voz del asistente ya suena. */
const UMBRAL_DE_SONIDO = 0.005;

/** RMS del micro a partir del cual se considera que el usuario habla (o tose). */
const UMBRAL_DE_VOZ = 0.02;

/** Silencio del micro tras el que la voz siguiente cuenta como un inicio nuevo. */
const PAUSA_ENTRE_VOCES_MS = 200;

export class Medidor {
  private contexto: AudioContext | null = null;
  private analizadores = new Map<Fuente, AnalyserNode>();
  private niveles: Record<Fuente, number> = { micro: 0, voz: 0 };
  private muestras = new Float32Array(1024);
  private sonando = false;
  private bucle = 0;

  /**
   * Del micro, en `performance.now()`: cuándo empezó la última voz y cuándo se oyó por
   * última vez. Son las marcas con las que se mide la Interrupción falsa.
   */
  inicioDeVoz: number | undefined;
  ultimaVoz: number | undefined;

  /** Se llama cuando la voz del asistente pasa de silencio a sonar, con `performance.now()`. */
  alEmpezarAOirse: ((instante: number) => void) | null = null;

  /** El navegador solo deja arrancar el audio tras un gesto: se llama al pulsar. */
  reanudar(): void {
    void this.asegurarContexto().resume();
  }

  escuchar(fuente: Fuente, pista: MediaStreamTrack): void {
    const contexto = this.asegurarContexto();
    const analizador = contexto.createAnalyser();
    analizador.fftSize = this.muestras.length;
    contexto.createMediaStreamSource(new MediaStream([pista])).connect(analizador);
    this.analizadores.set(fuente, analizador);
  }

  /** Nivel suavizado de 0 a 1. */
  nivel(fuente: Fuente): number {
    return this.niveles[fuente];
  }

  private asegurarContexto(): AudioContext {
    if (!this.contexto) {
      this.contexto = new AudioContext();
      this.bucle = requestAnimationFrame(this.medir);
    }
    return this.contexto;
  }

  private medir = () => {
    for (const [fuente, analizador] of this.analizadores) {
      analizador.getFloatTimeDomainData(this.muestras);
      let suma = 0;
      for (const m of this.muestras) suma += m * m;
      const rms = Math.sqrt(suma / this.muestras.length);
      const objetivo = Math.min(1, rms * 6);
      const anterior = this.niveles[fuente];
      this.niveles[fuente] = anterior + (objetivo - anterior) * (objetivo > anterior ? 0.5 : 0.15);
      if (fuente === "micro" && rms > UMBRAL_DE_VOZ) {
        const ahora = performance.now();
        if (this.ultimaVoz === undefined || ahora - this.ultimaVoz > PAUSA_ENTRE_VOCES_MS) this.inicioDeVoz = ahora;
        this.ultimaVoz = ahora;
      }
      if (fuente === "voz") {
        const suena = rms > UMBRAL_DE_SONIDO;
        if (suena && !this.sonando) this.alEmpezarAOirse?.(performance.now());
        this.sonando = suena;
      }
    }
    this.bucle = requestAnimationFrame(this.medir);
  };

  /** Suelta el audio. Se puede volver a usar después (el doble montaje de StrictMode lo hace). */
  cerrar(): void {
    cancelAnimationFrame(this.bucle);
    void this.contexto?.close();
    this.contexto = null;
    this.analizadores.clear();
  }
}
