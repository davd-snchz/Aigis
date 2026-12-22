# El backend corre en Docker y se publica en la tailnet con `tailscale serve`

Sustituye a la parte de [ADR 0003](0003-access-only-through-the-tailnet.md) que elegía el dominio propio. Lo demás de 0003 sigue en pie: la app solo se alcanza por la tailnet, pertenecer a ella hace de autenticación y el audio WebRTC va directo, sin STUN ni TURN.

El backend corre en un contenedor de Docker Compose, con la red del host para que el audio salga directo por la IP de la tailnet, la GPU por `/dev/dri` y `restart: unless-stopped` para que arranque con el PC. `tailscale serve` publica `http://127.0.0.1:8000` con HTTPS en el nombre `*.ts.net` de la máquina, en el puerto 8443, porque el 443 de esa IP ya lo usa otro servicio. Tailscale gestiona el certificado. La tecla global no entra en el contenedor: corre en el host como unidad de usuario de systemd, porque necesita el D-Bus de la sesión gráfica, que no existe hasta que el usuario entra.

Se prefiere a 0003 porque quita piezas: ni Caddy, ni token de Cloudflare, ni registro DNS, ni renovar certificados. El nombre de la marca en la URL no compensa ese mantenimiento en un asistente personal.

## Considered Options

- **Unidades de systemd de usuario y Caddy con el dominio propio (ADR 0003).** Se descarta por las piezas de más que pide mantener.
- **La tecla global dentro del contenedor, montando el socket del D-Bus de sesión.** Se descarta: el contenedor arranca antes de la sesión gráfica, el portal pide el `.desktop` en el home del host y puede no reconocer un proceso de otro espacio de nombres.
