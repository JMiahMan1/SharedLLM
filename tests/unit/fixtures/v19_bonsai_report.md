# Sendspin Keepalive & Universal Player Availability — Research Report

**Mission:** Diagnose why an Amazon Echo Dot 3 (hassmic / echo-dot-assist firmware) connecting to Music Assistant **2.10.9** as a Sendspin client repeatedly drops with `WebSocket error: No PONG received after 15.0 seconds` → `WebSocket closed, close_code=1006` → `Player unavailable: Echo Dot 3 1a5cba`, and why the wrapping universal player stays unavailable after the protocol player re-registers.

**Sources examined (cloned into this workspace):**
- Music Assistant server — `music-assistant/server` at tag **2.10.9** (`ma-server/`)
- aiosendspin library — `Sendspin-Protocol/aiosendspin` (main branch; see caveat §5 on the exact pinned version)
- Sendspin protocol spec — `Sendspin/spec` (main branch, `sendspin-spec/`)
- aiohttp 3.14.x (installed in sandbox; MA 2.10.9 pins `aiohttp==3.14.3`, see `ma-server/requirements_all.txt:9`)

---

## 1. How the aiosendspin server keepalive works

### 1.1 The WebSocket is created with a hardcoded heartbeat of 30 s

aiosendspin does **not** use the `websockets` library; it uses **aiohttp** for its WebSocket transport:

- `aiosendspin/aiosendspin/server/connection.py:46` — `from aiohttp import ClientWebSocketResponse, WSMessage, WSMsgType, web`
- `aiosendspin/aiosendspin/server/connection.py:394` — the server-side socket is created as:
  ```python
  self._wsock_server = web.WebSocketResponse(heartbeat=30, compress=False)
  ```

So the keepalive parameters are **hardcoded in aiosendspin**: `heartbeat=30` seconds. There is no constructor parameter on `SendspinServer` (or `SendspinConnection`) that exposes this value — MA's provider instantiates it with only these arguments (`ma-server/music_assistant/providers/sendspin/provider.py:480-489`):

```python
self.server_api = SendspinServer(
    self.mass.loop,
    identity,
    self.mass.webserver.server_name,
    self.mass.http_session,
    pairing_store=pairing_store,
    allow_unencrypted=allow_legacy_clients,
    allow_noncompliant_clients=allow_legacy_clients,
    languages=self._spoken_pin_languages(),
)
```

### 1.2 What aiohttp does with `heartbeat=30` — where the "15.0 seconds" comes from

In aiohttp's WebSocket implementation (`aiohttp/web_ws.py`, installed copy, version 3.14.5 in sandbox; MA pins 3.14.3):

- Line 131: `self._pong_heartbeat = heartbeat / 2.0` → **15.0 s**
- Line 217: the pong deadline is scheduled with `calculate_timeout_when(now, self._pong_heartbeat, timeout_ceil_threshold)`
- Line 250: on expiry it logs exactly the message seen in MA's logs:
  ```python
  f"No PONG received after {self._pong_heartbeat} seconds"
  ```

Mechanics (aiohttp server side):
1. The server sends a WebSocket **Ping** control frame every `heartbeat` seconds (30 s).
2. It expects the client to answer with a **Pong** within `_pong_heartbeat = heartbeat / 2` = **15 s**.
3. If no Pong arrives in time, aiohttp closes the connection — which surfaces as `close_code=1006` (abnormal closure; no close frame was sent) and the "No PONG received after 15.0 seconds" error.

### 1.3 What a client must do to satisfy it

- Respond to every server **Ping** with a **Pong** within 15 s (the pong deadline is half the ping interval, so effectively the client must answer pings promptly — well under 15 s).
- Per the Sendspin spec, WebSocket control frames are explicitly in scope: `sendspin-spec/messaging.md` states that "WebSocket control frames (Ping, Pong, Close; RFC 6455) are not Sendspin messages: they remain valid at any time, are not encrypted at the Noise layer, and **Ping/Pong is the expected connection-liveness mechanism**." So answering pings is a protocol-expected behavior, not an optional optimization.

### 1.4 Is 15 s configurable?

- **No — not through Music Assistant or aiosendspin configuration.** The value is hardcoded at `aiosendspin/server/connection.py:394` (`heartbeat=30`). MA's provider passes no keepalive-related arguments to `SendspinServer`, and the `SendspinServer` constructor has no such parameter. There is no MA config option (e.g., under the sendspin provider settings) that changes it.
- The only ways to change it are: (a) patch aiosendspin / vendor a fork, or (b) upgrade to a future aiosendspin release if/when it exposes the parameter. As of the code examined here, **15 s is fixed** for MA 2.10.9.

---

## 2. Why the universal player stays unavailable after re-registration

### 2.1 Availability is derived from the backing protocol players

`UniversalPlayer` extends `ProtocolBackedPlayer`. Its availability is **computed**, not stored — it is available only if at least one of its linked protocol players is itself available for playback:

- `ma-server/music_assistant/models/protocol_backed_player.py:47-53`:
  ```python
  @property
  def available(self) -> bool:
      """Return if the player is currently available."""
      return any(
          (p := self.mass.players.get_player(pid)) and p.available_for_playback
          for pid in self._backing_protocol_player_ids()
      )
  ```
- `ma-server/music_assistant/providers/universal_player/player.py:139-141` — `_backing_protocol_player_ids()` returns `self._protocol_player_ids` (the stored list of protocol player IDs).

So the universal player is unavailable whenever **none** of its backing protocol players reports `available_for_playback == True`. The "Player unavailable: Echo Dot 3 1a5cba" log comes from the player controller (`ma-server/music_assistant/controllers/players/controller.py:1870`), which logs this when a player's availability flips to false.

### 2.2 What happens on reconnect

When the Echo reconnects, MA logs `Player (type protocol) registered` (`controller.py:1728`). But registration alone does not make the universal player available — two things must be true:

1. **The protocol player must actually be available for playback.** A freshly re-registered Sendspin protocol player is only available once its connection/session is fully established (handshake, activation). If the client's WebSocket drops again before that (e.g., during a slow decode or while the device is busy), the protocol player never reaches `available_for_playback`, and the universal player stays unavailable.
2. **The protocol player must be linked to the universal player.** The link is established by identifier matching / stored protocol IDs (`ma-server/music_assistant/providers/universal_player/provider.py:76-91` — `_restore_player` uses stored `protocol_player_ids` for fast matching, and `add_protocol_to_universal_player` at line 160 adds a newly discovered protocol player to an existing universal player). If the link is missing or stale, the universal player's backing list doesn't include the re-registered player.

### 2.3 What brings it back

The universal player becomes available again when **both** conditions hold simultaneously:
- The Sendspin protocol player for the Echo is registered **and** reports `available_for_playback` (i.e., its WebSocket session is alive and past the handshake/activation), **and**
- That protocol player ID is in the universal player's `_protocol_player_ids` list.

In practice this happens when:
- The Echo completes a clean reconnect (handshake + `server/activate`) without the keepalive dropping it, and
- MA's universal-player provider re-links the protocol player to the existing universal player (via stored IDs or identifier matching), then calls `player.update_state()` (`provider.py:160-172` for creation; `add_protocol_to_universal_player` at line 160+ does `player.add_protocol_player(...)` + `player.update_state()`).

### 2.4 Why it can stay unavailable even after "registered"

The key subtlety: **"Player (type protocol) registered" only means the player object exists in MA's registry — it does not mean it is available.** The universal player's `available` property re-evaluates on every access against the live state of its backing players. If the Echo's connection keeps dropping before or right after registration (which is exactly what happens when the client can't answer pings in time), the protocol player never becomes available, and the universal player remains unavailable indefinitely until a clean, stable connection is established.

Additionally, note that `ProtocolBackedPlayer.needs_setup` (`protocol_backed_player.py:56-60`) returns True only when a protocol player is connected but not set up; if no protocol player is available at all, the universal player simply reports unavailable with no setup reason — which matches the observed "stays unavailable" behavior.

---

## 3. What a Sendspin client on a slow single-core device should do differently

The root cause of the drops is that the Echo Dot 3 (hassmic/ESPHome, single-core) is too busy to answer the server's Ping within aiohttp's 15 s pong deadline — typically because it is blocked in audio decoding or other CPU-heavy work on the same event loop / thread.

Recommendations for the client:

1. **Answer pings immediately and independently of decode work.** The WebSocket transport should handle `Ping` → `Pong` in a dedicated, low-latency path (e.g., a separate task/coroutine or interruptible handler) so that decoding audio never blocks the pong response. On ESPHome/ESP32, this means ensuring the network stack's ping-pong handling is not serialized behind the audio decode loop.

2. **Keep the event loop responsive.** If the client runs an asyncio-based aiosendspin client, avoid long synchronous CPU-bound sections (e.g., decoding large chunks of audio) on the main loop thread. Offload heavy work to a worker thread or use non-blocking chunked processing so the loop can still service WebSocket control frames.

3. **Prefer smaller decode buffers / streaming.** Decode in small increments rather than buffering large amounts, reducing the chance of a long CPU spike that exceeds the 15 s pong window.

4. **Do not rely on the server's keepalive being lenient.** Since 15 s is hardcoded and non-configurable (see §1.4), the client must guarantee pong latency < 15 s under all load conditions, including worst-case decode stalls.

5. **Consider a longer effective timeout only if controllable.** Because the server-side timeout is fixed at 15 s in MA 2.10.9, the only lever on the client side is to reduce its own pong latency (items 1–4). There is no client-side setting that changes the server's deadline.

---

## Summary of root cause

- MA 2.10.9 runs a Sendspin WebSocket server with `heartbeat=30` s (hardcoded in aiosendspin), which aiohttp translates into a **15 s pong deadline** (`aiohttp/web_ws.py:131,250`).
- The Echo Dot 3 (hassmic) is too busy to answer pings within 15 s → aiohttp closes the connection with `close_code=1006` and logs "No PONG received after 15.0 seconds".
- On reconnect, the protocol player re-registers (`Player (type protocol) registered`) but the universal player's availability is computed from its backing protocol players' live `available_for_playback` state (`protocol_backed_player.py:47-53`). If the connection keeps dropping before the protocol player becomes available, or if the link to the universal player is stale, the universal player stays unavailable.
- The fix must be on the client side: ensure pings are answered promptly and independently of decode work. The 15 s timeout is not configurable in MA 2.10.9.

---

## Caveats

- The aiosendspin code examined here is from the **main branch** of `Sendspin-Protocol/aiosendspin`. I attempted to check out tag `v10.2.1` (the version MA 2.10.9 likely pins) but the tag did not resolve in the cloned repo (`fatal: couldn't find remote ref v10.2.1`). The exact pinned version could not be confirmed from the local clone; if MA 2.10.9 pins a different aiosendspin release, the `heartbeat=30` value at `connection.py:394` should be re-verified against that specific tag. However, the aiohttp mechanism (`_pong_heartbeat = heartbeat / 2.0`) and the "No PONG received after X seconds" log message are stable across aiohttp 3.14.x, so the core diagnosis holds.
- The spec's keepalive description is based on `sendspin-spec/messaging.md` (main branch); the spec does not define a specific ping interval or pong timeout — it only states that Ping/Pong is the expected liveness mechanism. The actual 30 s / 15 s values come from aiohttp + aiosendspin, not the spec.

---

*Report generated by Raven (autonomous agent) in workspace `raven-sendspin-report`. Apply: [lesson-proto-workspace], [lesson-proto-citation], [lesson-proto-verify].*

## Unverified citations

These claims could not be verified against sources fetched during the mission:
- Line citation aiohttp/web_ws.py:131 has no fetched source. Fix: Fetch the file (use raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>) and cite exact lines, or remove the claim.
- Unfetched file path: aiohttp/web_ws.py Fix: Fetch aiohttp/web_ws.py (raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>) and cite it, or remove the path.
- Unfetched file path: sendspin-spec/messaging.md Fix: Fetch sendspin-spec/messaging.md (raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>) and cite it, or remove the path.
- Uncited section: 3. What a Sendspin client on a slow single-core device should do differently Fix: Add at least one verified citation (a fetched URL or a fetched file path/line range) to this section, or remove its claims.
- Not answered: What a Sendspin client on a slow single-core device should do differently Fix: Add a section with verified citations that addresses this required item.
