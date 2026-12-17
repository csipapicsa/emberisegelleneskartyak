# Voice chat: monitoring (idea, not built)

Questions: do players use voice, does it work, how much data does it move, per room?
Written 2026-12-17 after looking at what the server can see today. Nothing here is implemented.

## What the server can see today

| Source | Sees | Does not see |
|---|---|---|
| `/api/voice/credentials` (325 calls / 24 h) | players who loaded a room page | whether a mic was on |
| coturn log (`journalctl -u coturn`) | errors only, e.g. `peer IP 10.x denied` | allocations, bytes, which room |
| coturn Prometheus (port 9641) | off; needs a root edit of `/etc/coturn/turnserver.conf` | would only count relayed traffic |
| Game WebSocket | `voice_offer/answer/ice/ready` pass through, uncounted | the audio |

Why server-side transfer numbers can't answer the question:

- Audio is browser-to-browser (P2P mesh). It only touches this server when a direct path fails (CGNAT,
  strict NAT). A room with perfect voice shows 0 bytes here, the same as a room nobody uses.
- Voice connects automatically for everyone ([TODO.md](../TODO.md), "Measuring voice chat use"), so connection
  counts and TURN allocations say nothing about use. Bytes flow even with nobody speaking.
- The `peer IP ... denied` errors are normal ICE behaviour: clients offer private addresses and coturn refuses
  them (that is the protection working). 24 h sample: 598 lines, many different peers (10.x, 192.168.56.1 =
  VirtualBox), bursts at 08-09, 13 and 18 h = game hours. Not a probe.

Only the browser knows. `RTCPeerConnection.getStats()` has it all.

## Design

### Client (`static/js/voice.js`), every ~10 s while connected

Per peer connection, from `getStats()`:

- `iceConnectionState`; selected candidate pair type (`host` / `srflx` / `relay`) = direct or relayed
- inbound-rtp audio: `bytesReceived`, `packetsLost`, `jitter`, `audioLevel`, `totalAudioEnergy`
- outbound-rtp audio: `bytesSent`
- candidate-pair `currentRoundTripTime`
- own mute state (not mic content)

"Heard" = audible incoming sound (`totalAudioEnergy` grows) while the page is in the foreground. This is the
receiving-side definition already in the TODO; it separates "connected" from "used".

Send one small summary over the existing WebSocket (new event, e.g. `voice_stats`), validated and capped on the
server like the signaling messages (sizes, types, rate limit per session). Clients can send anything, so every
number is clamped before it is counted.

### Server: two sinks

1. **Prometheus, aggregates only** (new `eek_voice_*` in `server/metrics.py`):
   - `eek_voice_rooms_active`, `eek_voice_peers{state}` (connected / failed / closed)
   - `eek_voice_audio_bytes_total{direction, path}` with `path` = `direct` | `relay`
   - `eek_voice_relay_share` (derived in PromQL), `eek_voice_connection_failures_total`
   - histograms for round-trip time and packet loss
   - No room code and no session ID as a label: rooms are short-lived, so labels would create a new series per
     game.
2. **`analytics.db`, per room** (90 days, like the other analytics events): one row per voice session with a
   random row ID, not the room code: start, duration, peer count, relay share, total bytes in/out,
   mean loss, failures, "heard" band (0 / <1 / 1-5 / 5-15 / 15+ min). Grafana can chart it through the SQLite
   datasource already used for the ESP32 dashboard.

Dashboard: a "Voice" row in `deploy/monitoring/make_dashboard.py` (rooms with voice, relay share, bytes/s,
failures, p95 loss and RTT, "heard" share of games).

### Optional: coturn

Enable `prometheus` in coturn for the relayed share only (root edit, then reload). Low value next to the client
stats; the client already reports `relay` vs `direct`. If enabled, never turn on per-username labels: the
username contains the session ID.

## Expectations to compare against

- Opus speech: about 4-5 kB/s per direction per peer. A full 5-player mesh uploads 4 streams per client, so
  20 kB/s or less each. Numbers far from that mean something is off (silence suppression, wrong codec, no audio).
- Relay share is a health signal: a high share means players' networks block P2P and coturn carries the load
  (bandwidth cost, extra latency).

## Privacy

- No audio, no content, no IPs, no names, no room codes. Only counters and bands.
- Update the "Belső statisztika" text in [../operations/privacy.md](../operations/privacy.md) and the site
  notice: voice use is counted as whether audible sound arrived, without content.

## Tests and rollout

- pytest: `voice_stats` validation (clamping, size, rate limit), metric updates, analytics row.
- node test for the stats collection in `voice.js` (mock `getStats`), with a mutation check.
- Browser behaviour needs a manual two-device check, including one device on mobile data (forces `relay`).
- Needs a production restart: hand it over for a quiet time, never restart the live game ourselves.

## Open points

- Prod runs an older commit than `main` (see the release notes), so check what is deployed before building.
- `docs/features/voice.md` says credentials live 24 h; `server/voice.py` issues 6 h. Fix the doc.
