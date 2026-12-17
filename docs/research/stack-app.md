# Investigación: stack de la app multidispositivo

> Ticket: [#7](https://github.com/davd-snchz/Aigis/issues/7) · Mapa: [#1](https://github.com/davd-snchz/Aigis/issues/1) · Fecha: 2026-12-17
>
> Pregunta: ¿qué stack permite una app con la marca, usable en escritorio (Linux) y desde otros dispositivos (móvil, portátil) contra el backend del PC? Requisitos: captura de micro, **Modo push-to-talk** primero y **Modo manos libres** después, reproducción en streaming y, quizá, inferencia en el cliente (ONNX Runtime Web / WebGPU).
>
> Fuentes: documentación oficial (MDN, W3C, ONNX Runtime, Tauri, Electron, WebKitGTK, xdg-desktop-portal, Hyprland, Tailscale), el wiki de implementación de WebGPU del grupo `gpuweb` y bugs de WebKit. Lo que no está respaldado por una fuente primaria está marcado como **sin verificar**.

## TL;DR — Recomendación

1. **Una sola app web (SPA) servida por el backend del PC por HTTPS e instalable como PWA.** Es el único stack que llega a escritorio, móvil Android, iPhone y portátil con un único código, y lo que se usa en todas las variantes es el mismo motor web.
2. **HTTPS con Tailscale** (certificado de Let's Encrypt para `<pc>.<tailnet>.ts.net`). Resuelve a la vez el contexto seguro que exige el micro y el acceso desde fuera de casa. `localhost` ya cuenta como contexto seguro, así que en el propio PC funciona sin certificado.
3. **En escritorio, si se quiere tecla global de push-to-talk, añadir más adelante una capa fina nativa**, no una app distinta:
   - opción mínima: un *bind* de Hyprland (`bind`/`bindr` o `pass`/`global`) que avise al backend, y este reenvía "PTT on/off" a la PWA por WebSocket;
   - opción completa: envolver la **misma SPA** en **Tauri 2** y usar el portal `GlobalShortcuts` (que sí da pulsar y soltar en Wayland).
   **Descartar Electron**: su `globalShortcut` solo avisa al pulsar, no al soltar, y no aporta móvil.
4. **Inferencia en el cliente solo para el VAD (Silero, WASM)**, y solo en Modo manos libres. STT en el backend (GPU). WebGPU **no** se puede dar por hecho: en Linux con GPU AMD está detrás de un flag en Chrome, y en Firefox Linux solo en Nightly.
5. **Asumir primer plano en móvil.** En iOS el audio web se corta al pasar a segundo plano o bloquear la pantalla; la app es de "mantén pulsado y habla", no un asistente de fondo. Si algún día hace falta segundo plano real, la vía sería un envoltorio nativo (Tauri mobile/Capacitor) con sesión de audio nativa, y eso queda **fuera de la v1**.

## 1. Requisitos y cómo los cubre la plataforma web

### 1.1 Captura de micro y contexto seguro

- `getUserMedia()` solo existe en contextos seguros: "a page loaded using HTTPS or the `file:///` URL scheme, or a page loaded from `localhost`". En contexto inseguro `navigator.mediaDevices` es `undefined` ([MDN getUserMedia](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)).
- Son "potentially trustworthy": `https`/`wss`/`file`, `127.0.0.0/8`, `::1`, `localhost` y `*.localhost`. **Las IP de la LAN (`192.168.x.x`) no lo son** ([MDN Secure Contexts](https://developer.mozilla.org/en-US/docs/Web/Security/Secure_Contexts)).
  → Abrir `http://192.168.1.x:8000` desde el móvil **no da acceso al micro**. Hace falta HTTPS con un certificado en el que confíe el móvil.
- `AudioWorklet`, WebGPU y Screen Wake Lock también exigen contexto seguro ([MDN AudioWorklet](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorklet), [MDN WebGPU](https://developer.mozilla.org/en-US/docs/Web/API/WebGPU_API), [MDN Wake Lock](https://developer.mozilla.org/en-US/docs/Web/API/Screen_Wake_Lock_API)).

Opciones de certificado:

| Opción | Cómo | Pros | Contras |
|---|---|---|---|
| **Tailscale HTTPS** (recomendada) | MagicDNS + HTTPS en el panel; `tailscale cert` emite un certificado de Let's Encrypt para `maquina.tailnet.ts.net` (reto DNS-01, las claves se quedan en local) | Certificado público, válido en cualquier móvil sin instalar CA. Además da acceso remoto cifrado fuera de casa | Los nombres de máquina quedan en los logs públicos de Certificate Transparency. Caducan a los 90 días: renovar (o usar la integración con Caddy, que renueva sola). Rate limits de Let's Encrypt ([Tailscale KB 1153](https://tailscale.com/kb/1153/enabling-https)) |
| mkcert + CA local | Generar CA local e instalarla en cada dispositivo | Sin servicio externo | La CA de mkcert "is only trusted locally, on your device" y está pensada para desarrollo ([web.dev](https://web.dev/articles/how-to-use-local-https)). Instalar una CA raíz en iOS/Android es manual y frágil |
| Dominio propio + Let's Encrypt (DNS-01) | Dominio de la marca apuntando a la IP interna | Encaja con la imagen de marca | Más piezas; para acceso desde fuera hace falta VPN o exponer el puerto |

Esto conecta con el punto abierto del mapa "Seguridad del acceso desde otros dispositivos": Tailscale resuelve TLS + red; la autenticación de la app queda pendiente para ese ticket.

### 1.2 Push-to-talk

- **Dentro de la app (cualquier stack):** botón "mantener pulsado" con Pointer Events (`pointerdown`/`pointerup`) y, en escritorio con la ventana enfocada, `keydown`/`keyup`. Funciona igual en PWA, Tauri y Electron.
- **Tecla global en escritorio (app sin foco):** aquí sí difieren los stacks (ver §2.3). La sesión del usuario es **Hyprland sobre Wayland** (comprobado: `XDG_SESSION_TYPE=wayland`, `xdg-desktop-portal-hyprland` instalado).

### 1.3 Reproducción en streaming

- **Web Audio + `AudioWorklet`** (Baseline desde abril de 2021): procesado en un hilo de audio aparte y de baja latencia ([MDN AudioWorklet](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorklet)). Es la vía natural para reproducir PCM a trozos (p. ej. s16 24 kHz que ya devuelve `qwentts.cpp`) recibidos por WebSocket, y para cortar en seco en una **Interrupción**.
- Alternativa: MSE con audio comprimido. En Safari hace falta `ManagedMediaSource`, que además solo se activa con `disableRemotePlayback = true` o con una alternativa AirPlay ([MDN ManagedMediaSource](https://developer.mozilla.org/en-US/docs/Web/API/ManagedMediaSource)). Más complejo y con más latencia; no compensa para PCM local.

### 1.4 Cancelación de eco (AEC)

- La especificación define `echoCancellation` como `true`/`false` o `"all"` / `"remote-only"`. `"all"` "MUST attempt to remove all sound being played by the system"; `"remote-only"` solo cancela el audio que llega por `RTCPeerConnection`; `true` debe cancelar al menos lo de `"remote-only"` y *should* cancelar todo ([W3C Media Capture and Streams](https://w3c.github.io/mediacapture-main/)).
- Chrome tiene un AEC por software siempre disponible que usa "an internal loopback" para obtener el audio reproducido, y AEC nativos opcionales en macOS/Windows ([Chrome: More native echo cancellation](https://developer.chrome.com/blog/more-native-echo-cancellation)).
- **Sin verificar:** si el AEC de cada navegador cancela el audio reproducido con Web Audio (y no por WebRTC). Con `true` la especificación solo garantiza lo de `"remote-only"`. Hay que **probarlo en un prototipo** en Chrome/Brave escritorio, Chrome Android y Safari iOS.
- Consecuencia: en **Modo push-to-talk el AEC es irrelevante** (el micro solo está abierto mientras se pulsa, y pulsar ya es la Interrupción). En **Modo manos libres** sí importa; si el AEC del navegador no basta, el plan B es mantener la lógica actual (ignorar el micro mientras habla el asistente) o recomendar auriculares.

### 1.5 Segundo plano y pantalla bloqueada (móvil)

- **iOS:** desde iOS 13.4 `getUserMedia` funciona en web apps añadidas a la pantalla de inicio ([WebKit bug 185448](https://bugs.webkit.org/show_bug.cgi?id=185448)). Pero un ingeniero de Apple explica que **Web Audio se trata como audio "Ambient"** y el sistema lo bloquea cuando la app deja de estar en primer plano ([WebKit bug 198277](https://bugs.webkit.org/show_bug.cgi?id=198277), comentario de Jer Noble, 2022-02-08). Además hay regresiones repetidas con `AudioContext` suspendido al pasar a segundo plano ([WebKit bug 237878](https://bugs.webkit.org/show_bug.cgi?id=237878)).
  → **En iPhone, la PWA solo funciona con la app en primer plano y la pantalla encendida.**
- Existe la propuesta `navigator.audioSession` (tipos `play-and-record`, `playback`, `ambient`…), todavía Editor's Draft de W3C ([Audio Session](https://w3c.github.io/audio-session/)). Qué navegadores la implementan y si arregla el segundo plano: **sin verificar**.
- **Screen Wake Lock** (Baseline 2025) evita que la pantalla se apague mientras se usa, pero se libera sola cuando la página deja de estar visible ([MDN Wake Lock](https://developer.mozilla.org/en-US/docs/Web/API/Screen_Wake_Lock_API)). Sirve para el Modo manos libres en primer plano, no para segundo plano.
- **Android (Chrome):** no se ha encontrado documentación primaria sobre captura de micro con la pestaña/PWA en segundo plano (**sin verificar**). Diseñar igualmente para primer plano.

### 1.6 Inferencia en el cliente (ONNX Runtime Web)

- Execution providers: `wasm` (CPU, todos los operadores), `webgpu`, `webgl`, `webnn` (solo un subconjunto de operadores en los de GPU) ([ORT Web](https://onnxruntime.ai/docs/tutorials/web/)).
- WASM multihilo solo "when the browser supports WebAssembly multi-threading and `crossOriginIsolated` mode is enabled" → el servidor debe mandar COOP/COEP. El modo `proxy` (worker) no funciona con CSP restrictivo ([ORT env flags](https://onnxruntime.ai/docs/tutorials/web/env-flags-and-session-options.html)).
- Límites: protobuf ≤ 2 GB (si no, datos externos), ArrayBuffer ~2 GB en Chrome, y **memoria WASM de 4 GB: "no way" de ejecutar modelos > 4 GB**. Los modelos se pueden cachear con Cache API u OPFS ([ORT large models](https://onnxruntime.ai/docs/tutorials/web/large-models.html)).
- **Disponibilidad de WebGPU** ([gpuweb Implementation Status](https://github.com/gpuweb/gpuweb/wiki/Implementation-Status)):

| Plataforma | Estado |
|---|---|
| Chrome Windows / macOS / ChromeOS | Sí, desde 113 |
| Chrome Android | Sí en Android 12+ con GPU ARM/Qualcomm/Intel (121); Imagination con Android 16+ (139); **Samsung Xclipse y otras: TBD** |
| **Chrome Linux** | Intel Gen12+ (144), NVIDIA en Wayland (147); **el resto (AMD incluido) detrás de flag** (`--enable-unsafe-webgpu` + flags de Vulkan/ANGLE) |
| Firefox | Windows 141; macOS Apple Silicon 145/147; **Linux solo Nightly** (previsto en 2026); Android detrás de flag |
| Safari macOS / iOS / iPadOS | Sí, activado por defecto en la versión 26 |
| WebKitGTK (Tauri en Linux) | No aparece en el wiki. WebKitGTK no documenta ninguna propiedad `enable-webgpu` en su API estable (la URL da 404) → **asumir que no** |

**Para el hardware del usuario** (RX 9060 XT, `gfx1200`, Hyprland/Wayland, navegador Brave = Chromium): WebGPU en el escritorio **no está activado por defecto**. Y en el propio PC tampoco hace falta, porque el backend está en la misma máquina con la GPU.

Conclusión para la arquitectura:
- **Silero VAD en el cliente sí**: es un modelo de ~2 MB que va de sobra en WASM. Ya hay una librería mantenida (`@ricky0123/vad-web`, Silero v5/v6 sobre ONNX Runtime Web) ([ricky0123/vad](https://github.com/ricky0123/vad)). Solo hace falta en Modo manos libres; en push-to-talk el turno lo marca el botón.
- **STT en el cliente no, como base**: Whisper large-v3-turbo no cabe cómodamente en las restricciones de WASM/móvil y WebGPU no está garantizado en Linux/AMD ni en todos los Android. Mejor que el cliente envíe PCM (16 kHz mono) y que el STT corra en el backend con la GPU. La decisión fina sobre dónde va cada modelo es de otro ticket; esto solo aporta las restricciones.
- **Detector de turnos**: solo en manos libres. Si es pequeño (Namo es un clasificador de texto) podría ir en cualquiera de los dos lados, pero necesita la transcripción, que estará en el backend → más simple en el backend.

## 2. Comparativa de stacks

### 2.1 Tabla resumen

| | Web/PWA servida por el backend | Tauri 2 (escritorio) | Tauri 2 mobile | Electron | Capacitor (otras) |
|---|---|---|---|---|---|
| Motor web | El navegador del dispositivo | Linux: **WebKitGTK** (versión de la distro); Windows: WebView2 (Chromium); macOS: WKWebView ([Tauri webview versions](https://v2.tauri.app/reference/webview-versions/)) | Android: WebView del sistema (Chromium); iOS: WebKit | Chromium empaquetado | WebView del sistema |
| Escritorio Linux | Sí (Chromium/Brave, Firefox) | Sí | — | Sí | No |
| Android / iPhone | **Sí, sin instalar nada** | — | Sí, compilando app (Android Studio / Xcode con Mac) | **No** | Sí |
| Micro | HTTPS o `localhost` | WebKitGTK cede la decisión del permiso a la app; si no se gestiona, se deniega en silencio (**sin verificar** en Tauri/wry actual; reportado por terceros) | Android: permisos en el manifest + puentear `onPermissionRequest` del WebView; iOS: `Info.plist` ([discusión Tauri #12732](https://github.com/orgs/tauri-apps/discussions/12732), guía comunitaria no verificada por los mantenedores) | Sí (Chromium) | Sí, con plugin de permisos |
| Tecla global PTT (pulsar **y soltar**) | No (solo con foco). Rodeo: *bind* del compositor → backend → WebSocket | Plugin `global-shortcut`: da `Pressed`/`Released`, **pero se apoya en `global-hotkey`, que es "Linux (X11 Only)"** ([plugin](https://v2.tauri.app/plugin/global-shortcut/), [global-hotkey](https://github.com/tauri-apps/global-hotkey)). En Wayland: usar el portal `GlobalShortcuts` desde Rust | No aplica | `globalShortcut` solo documenta el callback "when the registered shortcut is pressed": **no hay evento al soltar**. En Wayland va por el portal ([Electron globalShortcut](https://www.electronjs.org/docs/latest/api/global-shortcut)) | No aplica |
| WebGPU / ORT Web | Según navegador (§1.6) | WebKitGTK: asumir que no | Android Chromium: según GPU; iOS 26: sí | Chromium; se puede forzar el flag en la propia app (**sin verificar** en AMD/Linux) | Según WebView |
| AEC | El del navegador (§1.4) | WebKitGTK/GStreamer: **sin verificar** | Según WebView | Chromium | Según WebView |
| Segundo plano en móvil | iOS: no fiable (§1.5) | — | Posible con código nativo (sesión de audio / servicio en primer plano) | — | Igual que Tauri mobile |
| Esfuerzo | **Bajo**: un solo frontend, sin builds nativos | Medio: Rust, empaquetado, diferencias WebKitGTK vs Chromium | Alto: toolchains Android/iOS, permisos, firma | Medio; binario grande (~Chromium) | Medio-alto |

### 2.2 Por qué la PWA como base

- Una sola base de código y un solo motor para cada dispositivo: lo que se ve en el móvil es lo que se ve en el escritorio. Encaja con "usar la app en cualquier dispositivo".
- El backend en Python sirve los estáticos y el WebSocket en el mismo origen. Así no hay CORS y es fácil poner COOP/COEP si algún día hace falta WASM multihilo.
- La marca (tipografía, colores, animaciones del orbe/forma de onda) es CSS/Canvas/WebGL normal; ningún stack nativo aporta nada ahí.
- Es la base que **reutilizan** Tauri/Capacitor si más adelante hacen falta: envolver una SPA existente es incremental.

### 2.3 Tecla global de push-to-talk en el escritorio (Hyprland)

- El portal `org.freedesktop.portal.GlobalShortcuts` emite `Activated` y `Deactivated` (pulsar y soltar), justo lo que necesita el push-to-talk ([xdg-desktop-portal GlobalShortcuts](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.GlobalShortcuts.html)). Hyprland lo implementa con XDPH: `bind = …, global, appid:nombre`, y `hyprctl globalshortcuts` lista los registrados. También tiene binds de soltar (flag `r`, `bindr`) y el dispatcher `pass`, que en las versiones recientes pasa pulsar y soltar a una ventana ([Hyprland wiki: global keybinds](https://wiki.hypr.land/configuring/core/binds/globals/), [Hyprland wiki: binds 0.52](https://wiki.hypr.land/0.52.0/Configuring/Binds/)).
- Electron también usa el portal en Wayland, pero su API pública solo expone el "pressed" → no sirve para mantener pulsado.
- **Opción mínima sin app nativa:** en `hyprland.conf`, `bind` (pulsar) y `bindr` (soltar) ejecutan un comando que llama al backend (`curl -X POST …/ptt/start|stop`), y el backend avisa a la PWA abierta por WebSocket. Coste: casi cero. Limitación: solo el PC con Hyprland; requiere que la PWA esté abierta (puede estar minimizada en otro workspace; **sin verificar** que Chromium no estrangule el micro/audio de una pestaña oculta mientras graba).
- **Opción completa:** Tauri 2 + portal GlobalShortcuts desde Rust (p. ej. con un crate de portales). Merece la pena solo si la opción mínima se queda corta.

## 3. Recomendación concreta para la spec

1. **Frontend:** SPA (framework a elegir en el ticket de diseño/marca) con manifest PWA y service worker. Captura con `getUserMedia({audio:{echoCancellation:true, noiseSuppression:true, autoGainControl:true}})` → `AudioWorklet` → PCM 16 kHz mono → WebSocket. Reproducción: PCM por WebSocket → `AudioWorklet` con cola, que se puede vaciar al instante para la Interrupción.
2. **Transporte:** un único WebSocket bidireccional (audio binario + eventos JSON: `ptt_start`, `ptt_end`, `transcripcion`, `texto_llm`, `audio_tts`, `interrupcion`). WebRTC no aporta nada para un solo cliente local y añade complejidad (salvo, quizá, un AEC más fiable en manos libres: a tener en cuenta en el prototipo).
3. **TLS/red:** Tailscale con HTTPS (`maquina.tailnet.ts.net`); en el propio PC, `http://localhost`.
4. **Inferencia en cliente:** solo Silero VAD (WASM) en Modo manos libres. Nada de WebGPU como requisito.
5. **Escritorio:** PWA instalada desde Brave/Chromium. PTT global con binds de Hyprland → backend en una primera fase; Tauri solo si hace falta más.
6. **Móvil:** PWA en primer plano + Wake Lock en manos libres. Sin segundo plano en la v1.

## 4. Pendiente de verificar con prototipo

- AEC real de Chrome/Brave escritorio, Chrome Android y Safari iOS cuando la voz se reproduce con Web Audio (no WebRTC).
- Latencia de ida y vuelta de captura → WebSocket → backend en LAN y por Tailscale (DERP vs conexión directa).
- Comportamiento de Chromium con la PWA minimizada mientras graba (para el PTT global por binds de Hyprland).
- Comportamiento real de Android Chrome/PWA en segundo plano y con la pantalla bloqueada.
- Si se elige Tauri: permisos de micro en WebKitGTK 2.54 (versión instalada: `webkit2gtk-4.1 2.54.3`) a través de wry.
