# The backend runs in Docker and is published on the tailnet with `tailscale serve`

It supersedes the part of [ADR 0003](0003-access-only-through-the-tailnet.md) that chose our own domain. The rest of 0003 still stands: the app is only reachable through the tailnet, belonging to it acts as authentication and the WebRTC audio goes straight, without STUN or TURN.

The backend runs in a Docker Compose container, with the host network so the audio goes out straight over the tailnet IP, the GPU through `/dev/dri` and `restart: unless-stopped` so it starts with the PC. `tailscale serve` publishes `http://127.0.0.1:8000` with HTTPS on the machine's `*.ts.net` name, on port 8443, because port 443 of that IP is already used by another service. Tailscale manages the certificate. The global key doesn't go in the container: it runs on the host as a systemd user unit, because it needs the graphical session's D-Bus, which doesn't exist until the user logs in.

It is preferred to 0003 because it removes pieces: no Caddy, no Cloudflare token, no DNS record, no renewing certificates. The brand's name in the URL doesn't make up for that maintenance in a personal assistant.

## Considered Options

- **systemd user units and Caddy with our own domain (ADR 0003).** Rejected for the extra pieces it asks to maintain.
- **The global key inside the container, mounting the session D-Bus socket.** Rejected: the container starts before the graphical session, the portal asks for the `.desktop` in the host's home and it may not recognise a process from another namespace.
