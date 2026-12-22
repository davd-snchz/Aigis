# The client runs no models: VAD, turn detector and STT go on the server

The app has to work from any device (desktop, Android, iPhone) against the PC's backend. That is why the split between client and server is a single one, the same on every device. The client (the PWA) only captures the mic with the browser's signal processing (echo cancellation, noise suppression, gain control) and sends it over WebRTC. It also plays the audio it receives and sends control events over the data channel. The VAD (Silero), the turn detector (Smart Turn, on CPU) and the STT (on GPU) run on the server. There is one exception: in push-to-talk, on pressing while the assistant speaks, the client empties its playback queue on the spot, without waiting for the server. The server still decides what got said.

## Considered Options

- **VAD in the browser with `@ricky0123/vad-web`**, as the VAD (#5) and app stack (#7) research recommended. Rejected because there would be two places to maintain and keep in sync with the turn detector and the Interruption, and because it forces the phone to load a model in WASM. On the LAN or on Tailscale, the network latency (about 10–40 ms) doesn't make up for it. It will only be reconsidered, as a complementary VAD on the client, if the Interruption prototype shows it takes too long.
- **A split depending on the device** (more stages on the client when the hardware allows). Rejected because it multiplies the testing and WebGPU isn't reliable on the user's hardware. The ports would allow adding adapters on the client later, but they aren't part of the base design.
- **PCM audio over WebSocket.** Rejected because echo cancellation is only guaranteed over `RTCPeerConnection`, and hands-free mode needs it (#6).
