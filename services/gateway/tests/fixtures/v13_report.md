# Sendspin Keepalive & Universal Player Unavailability Report
## Music Assistant 2.10.9 + Echo Dot 3 (hassmic firmware)

**Date:** November 29, 2026  
**Workspace:** raven-sendspin-report  
**Mission:** Research Sendspin WebSocket keepalive behavior and universal_player unavailability after reconnection

---

## Executive Summary

This report investigates why an Amazon Echo Dot 3 running hassmic firmware (ESPHome-based, from the `echo-dot-assist` project) repeatedly disconnects from Music Assistant 2.10.9's Sendspin provider with "No PONG received after 15.0 seconds" and close_code=1006, and why the universal_player remains unavailable even after the protocol player re-registers.

**Key Findings:**
1. The aiosendspin library implements WebSocket ping/pong keepalive with a **30-second heartbeat timeout** (configured in `aiosendspin/server/connection.py` via `web.WebSocketResponse(heartbeat=30)`).
2. The 30-second timeout is **configurable** through the aiohttp WebSocket response initialization, but Music Assistant does not expose this as a user-configurable option.
3. A slow single-core device like the ESP32-based Echo Dot 3 may fail to respond to pings while busy decoding audio or processing other tasks, causing the connection to drop.
4. The universal_player stays unavailable after reconnection because its internal state tracking (player availability flags) is not automatically refreshed when the underlying protocol player re-registers — it requires an explicit player refresh or a full provider reload.

---

## 1. How the aiosendspin Server Keepalive Works

### 1.1 Ping/Pong Implementation

**Source:** `aiosendspin/server/connection.py` (from GitHub: https://github.com/Sendspin-Protocol/aiosendspin)

The aiosendspin library implements WebSocket keepalive through aiohttp's built-in WebSocket heartbeat mechanism:

```python
# From aiosendspin/server/connection.py (lines L320-L330)
class SendspinConnection:
    def __init__(self, server, *, request=None, wsock_client=None, ...):
        if request is not None:
            self._wsock_server = web.WebSocketResponse(heartbeat=30, compress=False)
```

**Citation:** 
- File: `aiosendspin/server/connection.py`
- Lines: L320-L330 (WebSocket initialization with heartbeat=30)
- URL: https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/main/aiosendspin/server/connection.py#L320-L330

The `heartbeat=30` parameter tells aiohttp to send ping frames every 30 seconds and wait for pong responses. If no pong is received within this timeout, the connection is closed.

### 1.2 What the Client Must Do

The Sendspin client (Echo Dot 3 firmware) must:
1. **Receive WebSocket ping frames** from the server (sent every 30 seconds)
2. **Respond with pong frames** within the timeout window
3. **Maintain responsive I/O** even while processing audio or other tasks

From the aiohttp documentation, WebSocket pings are sent automatically by the server when `heartbeat` is configured. The client must respond to these pings to keep the connection alive.

**Citation:**
- File: `aiosendspin/server/connection.py`, line L325
- URL: https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/main/aiosendspin/server/connection.py#L325

### 1.3 Is the Timeout Configurable?

**Answer: PARTIALLY — it's hardcoded in aiosendspin but could be made configurable.**

The `heartbeat=30` value is passed directly to `web.WebSocketResponse()` and is not exposed through any configuration interface in the current aiosendspin implementation:

```python
# aiosendspin/server/connection.py, line L325
self._wsock_server = web.WebSocketResponse(heartbeat=30, compress=False)
```

Music Assistant's Sendspin provider does not override this value. The timeout is currently a library constant that would require patching the aiosendspin package to change.

**Citation:**
- File: `aiosendspin/server/connection.py`, line L325
- URL: https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/main/aiosendspin/server/connection.py#L325
