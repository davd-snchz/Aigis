# La app solo se alcanza por la tailnet, con el dominio propio como nombre

> Sustituido en parte por [ADR 0004](0004-despliegue-con-docker-y-tailscale-serve.md): el dominio propio con Caddy y Cloudflare deja paso a `tailscale serve` con el nombre `*.ts.net`.

La app es una PWA servida por el backend del PC. Los demás dispositivos llegan a ella solo por Tailscale. Un subdominio propio, gestionado en Cloudflare DNS sin proxy, apunta a la IP de la tailnet del PC, y el certificado de Let's Encrypt se saca con el reto DNS-01 de Cloudflare. En el propio PC basta con `http://localhost`. El audio WebRTC va directo entre dispositivo y PC, cifrado por WireGuard, sin STUN ni TURN, en casa y fuera. Nada queda expuesto a internet. Un asistente personal con el micro abierto y la GPU de casa no tiene por qué estarlo, así que pertenecer a la tailnet hace de autenticación.

## Considered Options

- **Cloudflare Tunnel con hostname público.** Se descarta porque el túnel no lleva UDP. Fuera de casa, el audio tendría que pasar por un TURN (Cloudflare Realtime TURN), es decir, por un relay externo y con un salto más de latencia. Además, exponerlo obliga a montar autenticación desde el primer día, y Cloudflare Access tiene problemas conocidos con las PWA cuando caduca la sesión.
- **Demo pública para enseñar el proyecto.** Queda fuera de alcance: dejaría la GPU de casa a desconocidos y obligaría a controlar el abuso. Para enseñarlo se usará una página del proyecto en la web personal, con vídeo.
- **`tailscale serve` con el nombre `*.ts.net`.** Funciona igual, pero se prefiere el dominio propio por la marca.
