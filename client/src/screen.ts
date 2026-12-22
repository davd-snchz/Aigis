import { useEffect } from "react";

/** A phone or a tablet: the primary pointer is a finger. */
const isMobile = () => matchMedia("(pointer: coarse)").matches;

/**
 * While `active`, on mobile, asks the browser not to turn the screen off (Wake Lock):
 * in hands-free nobody touches the screen and the app only works in the foreground. The
 * browser releases the lock when the app is hidden; it is asked for again on return.
 */
export function useKeepScreenOn(active: boolean) {
  useEffect(() => {
    if (!active || !isMobile() || !("wakeLock" in navigator)) return;
    let lock: WakeLockSentinel | undefined;
    let current = true;
    const request = async () => {
      if (document.visibilityState !== "visible" || (lock && !lock.released)) return;
      try {
        const fresh = await navigator.wakeLock.request("screen");
        if (current) lock = fresh;
        else void fresh.release();
      } catch (error) {
        console.warn("No se pudo mantener la pantalla encendida", error);
      }
    };
    void request();
    document.addEventListener("visibilitychange", request);
    return () => {
      current = false;
      document.removeEventListener("visibilitychange", request);
      void lock?.release();
    };
  }, [active]);
}
