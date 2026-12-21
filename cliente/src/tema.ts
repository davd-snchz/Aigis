import { useCallback, useEffect, useState } from "react";

export type Tema = "oscuro" | "claro";

const CLAVE = "tema";

/** El tema de la app: oscuro por defecto; el botón y la tecla T pasan al otro. Se recuerda. */
export function useTema(): [Tema, () => void] {
  const [tema, setTema] = useState<Tema>(() =>
    localStorage.getItem(CLAVE) === "claro" ? "claro" : "oscuro",
  );
  const cambiar = useCallback(() => setTema((t) => (t === "oscuro" ? "claro" : "oscuro")), []);

  useEffect(() => {
    localStorage.setItem(CLAVE, tema);
    document.documentElement.dataset.tema = tema;
  }, [tema]);

  useEffect(() => {
    const tecla = (evento: KeyboardEvent) => {
      if (evento.repeat || evento.ctrlKey || evento.metaKey || evento.altKey) return;
      if (evento.key === "t" || evento.key === "T") cambiar();
    };
    window.addEventListener("keydown", tecla);
    return () => window.removeEventListener("keydown", tecla);
  }, [cambiar]);

  return [tema, cambiar];
}
