import { useCallback, useEffect, useState } from "react";

export type Tema = "dark" | "light";

const CLAVE = "theme";

/** El tema de la app: oscuro por defecto; el botón y la tecla T pasan al otro. Se recuerda. */
export function useTema(): [Tema, () => void] {
  const [tema, setTema] = useState<Tema>(() =>
    localStorage.getItem(CLAVE) === "light" ? "light" : "dark",
  );
  const cambiar = useCallback(() => setTema((t) => (t === "dark" ? "light" : "dark")), []);

  useEffect(() => {
    localStorage.setItem(CLAVE, tema);
    document.documentElement.dataset.theme = tema;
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
