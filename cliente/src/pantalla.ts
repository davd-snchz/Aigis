import { useEffect } from "react";

/** Un móvil o una tableta: el puntero principal es un dedo. */
const esMovil = () => matchMedia("(pointer: coarse)").matches;

/**
 * Mientras `activo`, en el móvil, pide al navegador que no apague la pantalla (Wake Lock):
 * en manos libres nadie toca la pantalla y la app solo funciona en primer plano. El
 * navegador suelta el bloqueo al ocultarse la app; se vuelve a pedir al volver.
 */
export function useMantenerPantalla(activo: boolean) {
  useEffect(() => {
    if (!activo || !esMovil() || !("wakeLock" in navigator)) return;
    let bloqueo: WakeLockSentinel | undefined;
    let vigente = true;
    const pedir = async () => {
      if (document.visibilityState !== "visible" || (bloqueo && !bloqueo.released)) return;
      try {
        const nuevo = await navigator.wakeLock.request("screen");
        if (vigente) bloqueo = nuevo;
        else void nuevo.release();
      } catch (error) {
        console.warn("No se pudo mantener la pantalla encendida", error);
      }
    };
    void pedir();
    document.addEventListener("visibilitychange", pedir);
    return () => {
      vigente = false;
      document.removeEventListener("visibilitychange", pedir);
      void bloqueo?.release();
    };
  }, [activo]);
}
