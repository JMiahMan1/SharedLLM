# Logging Service

Redis-backed log ingestion, storage, and real-time streaming for the SharedLLM SOA architecture.

## Architecture

```text
Every Python service          POST /api/logs, /api/logs/batch        +-------------+
(gateway, identity, execution, ------------------------------------> |  Logging    |
 automation, telemetry, health,                                      |  Service    |
 geo, bible, storage, control_plane,                                 +------+------+
 workspace_runtime, garden, dns, homehub,                                   |
 rag)                                                                       |
                            +-----------------+-----------------+-------------+
                            v                 v                 v
                     +-------------+   +-------------+   +-------------+
                     | Redis       |   | Redis       |   | WebSocket   |
                     | Sorted Sets |   | PubSub      |   | Clients     |
                     | logs:*      |   | logs:stream |   | (UI)        |
                     +-------------+   +-------------+   +-------------+
```

The gateway ships request lines; every service also installs
`services/common/central_log.py`, which ships its WARNING and above lines and
its audit lines. The gateway is not the only sender any more.

## Storage Model

**Redis Sorted Sets** (score is the Unix timestamp, member is the JSON entry)

| Key | Holds | Retention and budget |
| --- | --- | --- |
| `logs:entries` | Every ordinary entry | Time retention only for WARNING and above |
| `logs:entries:info` | Index of INFO entries | Trimmed by `log_max_entries` and `log_info_max_bytes` |
| `logs:entries:important` | Index of WARNING+ entries | Read by a `level=warning,error` filter, so INFO volume cannot hide a warning |
| `logs:entries:info:bytes` | Bytes held by INFO | Maintained with the INFO index |
| `logs:audit` | Account and admin events | `log_audit_retention_days` (90 by default), never trimmed by INFO |

Routine INFO can never evict a warning, an error or an audit line: the INFO
index is trimmed alone, oldest first, until both its count and byte budgets
fit. Warnings and errors stay for the full `log_retention_days`.

**Redis PubSub** (`logs:stream`)

- Real-time broadcast channel for WebSocket clients
- Every ingested entry is published to this channel, audit entries included

## Configuration

| Setting | Default | Description |
| --- | --- | --- |
| `REDIS_URL` (env) | `redis://redis:6379/0` | Redis connection string |
| `log_retention_days` (Identity setting → `LOG_RETENTION_DAYS`) | `30` | Days warnings and errors are kept before deletion |
| `log_max_entries` (Identity setting → `LOG_MAX_ENTRIES`) | `50000` | Count budget for routine INFO only; it never trims a warning, error or audit line |
| `log_info_max_bytes` (Identity setting → `LOG_INFO_MAX_BYTES`) | `33554432` | Byte budget for routine INFO (about 80,000 entries) |
| `log_audit_retention_days` (Identity setting → `LOG_AUDIT_RETENTION_DAYS`) | `90` | Days account and admin events are kept in `logs:audit` |
| `INTERNAL_SECRET` (env) | *(required)* | Service-to-service authentication |

Why 50,000 INFO entries: before filtering, 10,000 entries covered about nine
hours, and 9,990 of them were routine poll lines. The filtered log sees about
10 non-poll lines in those nine hours (roughly 27 a day). Seven days is about
190 entries at that rate, so 50,000 is more than two hundred times the target
even before allowing for state-changing requests; at 400 bytes an entry the
32 MiB budget is about 80,000 entries. Whichever budget is reached first trims
the oldest INFO, never a warning.

Defaults are in `services/config.py`. The service reads the Identity settings
once at startup (`resolve_runtime_config()` in its lifespan), so a change takes
effect when the logging container restarts.

## API Endpoints

### Ingest a Log Entry

```text
POST /api/logs
POST /log
POST /logs
```

**Headers:**

- `X-Internal-Secret: <secret>`

**Body:**

```json
{
  "user_id": "system",
  "service": "gateway",
  "level": "INFO",
  "message": "Request processed successfully",
  "context": {"request_id": "abc123"},
  "audit": false
}
```

`audit: true` stores the entry in `logs:audit` (the account/admin stream)
instead of the ordinary log. Every service's shared handler uses the batch
form:

```text
POST /api/logs/batch
{"entries": [{"service": "homehub", "level": "WARNING", "message": "...", "context": {...}}]}
```

### Fetch Recent Logs

```text
GET /logs?limit=50&service=gateway&user_id=...   (same as GET /api/logs)
GET /api/admin/logs?limit=100&service=execution
```

All reads require `X-Internal-Secret`. From the browser the only route is the
gateway's **admin-only** `GET /api/admin/logs`; the gateway's old
unauthenticated `GET`/`DELETE /api/logs` were removed on 2026-10-15
(`411e51d3`) because anyone could read or wipe the system logs through them.

**Query Parameters:**

- `limit` (int, default 100, max 5000): Number of entries to return
- `service` (string, optional): Filter by service name
- `user_id` (string, optional): Filter by user ID (admins see all)
- `level` (string, optional, `/api/admin/logs`): comma-separated levels, e.g.
  `warning,error` (`warning` also matches `WARN`). Reads the protected
  warning/error index rather than paging past routine INFO.
- `stream` (string, optional, `/api/admin/logs`): `audit` reads the account
  and admin audit stream. `GET /api/admin/audit` is the same read, named.

What is in the log: state-changing gateway requests (POST/PUT/PATCH/DELETE),
every 4xx/5xx response, and every service's WARNING and above lines. Successful
GET, HEAD and OPTIONS requests, and the few read-only polling POSTs
(`/api/communication/notes/read`, `/api/telemetry/device_health`,
`/execute/entity/search`), stay in the container log at DEBUG and are counted
per route instead. The gateway emits one `[route-volume]` INFO line an hour
with requests and errors per route, so volume is still visible without a line
per poll.

## Audit Stream

`logs:audit` holds account and admin events only, for
`log_audit_retention_days` (90 by default):

- sign-ins, failed sign-ins and sign-in lockouts
- admin setting changes (the key name, never the value)
- user creation and deletion
- device enrolment and removal
- role and permission changes
- credential reveals and shares

Services call `audit(event, user=..., origin=..., **fields)` from
`services/common/audit.py`. Identity's own `audit.record` also forwards every
database audit event to this stream.

Device events are deliberately absent: door, lock, garage, alarm and sensor
changes, and every device command, stay in HomeHub's own device history and
journal. They are never copied into the central log or this audit stream.

**Response:**

```json
[
  {
    "user_id": "system",
    "timestamp": "2026-05-15 17:36:42",
    "service": "gateway",
    "level": "INFO",
    "message": "Request processed successfully",
    "context": {"request_id": "abc123"}
  }
]
```

### Clear Logs (Admin Only)

```text
DELETE /api/admin/logs      (same handler as DELETE /api/logs)
```

Requires `X-Internal-Secret`; from the browser, the gateway's admin-only
`DELETE /api/admin/logs`.

### WebSocket Stream

```text
WS /api/logs/stream
WS /logs/stream
```

Streams each new log entry (a JSON object in the log entry format) from Redis
PubSub. The client's heartbeat `{"type": "ping"}` is answered with
`{"ping": true}` (the UI's `lib/wsManager.ts` reconnects when a ping goes
unanswered), and the subscription ends as soon as the client leaves.
Authenticated by `?token=`: the internal secret or an **admin's** API key
(Identity's `validate-api-key`); anything else is refused before the socket is
accepted. Caddy routes `/api/logs/stream*` straight to this service.

Used by Jarvis Lab → Admin view → Live Telemetry. Admin → Database & Audit →
Audit Trail reads `GET /api/admin/logs`; the dashboard's admin-only **Recent
Problems** panel reads `GET /api/admin/logs?level=warning,error` (its Clear
button, after a confirm, empties the whole log). The header bell does **not**
read logs: it shows the user's own notices from the telemetry outbox.

## Retention Cleanup

- A background task removes ordinary entries older than `LOG_RETENTION_DAYS`
  and audit entries older than `LOG_AUDIT_RETENTION_DAYS` (hourly).
- Every INFO write trims the INFO index to the newest `LOG_MAX_ENTRIES` and
  under `LOG_INFO_MAX_BYTES`. Warnings and errors are never trimmed by it, so
  they live the full retention window however much INFO arrives.
- `DELETE /api/admin/logs` clears every stream, audit included, on explicit
  admin request.

Logs are purged automatically; nothing needs doing by hand.

## Every Service Ships

`install_central_logging("<service>")` is called at startup in:
gateway, identity, execution, automation, telemetry, health, geo, bible,
storage, control_plane, workspace_runtime, garden, dns, homehub and rag.
The handler is non-blocking and batched: `emit` only queues an entry (bounded
queue, default 2,000) and a daemon thread POSTs batches. When the logging
service is down or the queue is full, entries are dropped and counted in
`handler.dropped`; nothing blocks, retries forever or logs the failure back
through the same handler.

HomeHub ships its warnings and errors. It does **not** ship device state or
command history: that remains in HomeHub's device history and journal.

## Security

- Every HTTP endpoint requires the `X-Internal-Secret` header (compared in constant time)
- Sensitive fields are redacted: `api_key`, `authorization`, `cookie`, `password`, `secret`, `token`, the GitHub/GitLab/Home Assistant/Nextcloud credential fields, etc.
- Bearer tokens, GitHub PATs, and GitLab tokens are pattern-matched and redacted
- Log messages and context fields are truncated to 4000 characters

## Migration from SQLite

The previous SQLite backend has been replaced with Redis. Key benefits:

- **No single-writer bottleneck**: Redis handles concurrent writes
- **Automatic rotation**: the hourly retention sweep plus the per-write cap, no manual pruning
- **Real-time streaming**: PubSub replaces manual WebSocket connection management
- **Persistence**: the logs live in Redis, which runs with `appendonly yes`; the logging container itself mounts no volume
- **Scalability**: sorted set queries are O(log(N)+M) vs SQLite's O(N) full scans

The old SQLite logs were not migrated.
