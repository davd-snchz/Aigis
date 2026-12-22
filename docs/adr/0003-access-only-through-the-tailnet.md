# The app is only reachable through the tailnet, with our own domain as its name

> Partly superseded by [ADR 0004](0004-deploy-with-docker-and-tailscale-serve.md): our own domain with Caddy and Cloudflare gives way to `tailscale serve` with the `*.ts.net` name.

The app is a PWA served by the PC's backend. The other devices reach it only through Tailscale. A subdomain of our own, managed in Cloudflare DNS without proxy, points at the PC's tailnet IP, and the Let's Encrypt certificate is obtained with Cloudflare's DNS-01 challenge. On the PC itself, `http://localhost` is enough. The WebRTC audio goes straight between device and PC, encrypted by WireGuard, without STUN or TURN, at home and away. Nothing is exposed to the internet. A personal assistant with the mic open and the home GPU has no reason to be, so belonging to the tailnet acts as authentication.

## Considered Options

- **Cloudflare Tunnel with a public hostname.** Rejected because the tunnel doesn't carry UDP. Away from home, the audio would have to go through a TURN (Cloudflare Realtime TURN), that is, through an external relay and with one more latency hop. Besides, exposing it forces setting up authentication from day one, and Cloudflare Access has known problems with PWAs when the session expires.
- **A public demo to show the project.** Out of scope: it would leave the home GPU to strangers and force abuse control. To show it, a project page on the personal website will be used, with a video.
- **`tailscale serve` with the `*.ts.net` name.** It works the same, but our own domain is preferred for the brand.
