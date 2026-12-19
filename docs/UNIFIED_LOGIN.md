# Unified login: Jarvis as the household's identity provider

One sign-in for the whole house. Jarvis issues short-lived OAuth2 authorization
codes (PKCE, S256), HomeHub delegates its "sign in with Home Assistant" flow to
Jarvis, and Music Assistant ends up served by a login the person never has to
type twice. Nothing long-lived ever leaves Jarvis, and no secret is ever placed
in a redirect.

## The shape of it

```
browser -> HomeHub /auth/authorize          (the app's HA login flow starts)
        -> 302 Jarvis UI /oauth/authorize    (only when Jarvis SSO is configured)
        -> 302 /login?next=...               (if not signed in; resumes after)
        -> POST /api/oauth/authorize         (browser's API key buys a code)
        -> 302 hub /auth/sso/callback?code   (code + state back to HomeHub)
HomeHub -> POST Identity /api/oauth/token    (code + PKCE verifier -> 15-min JWT)
         -> GET  Identity /api/oauth/userinfo (who is this token?)
         -> 302 app redirect_uri?code=...    (the app's own HA code; done)
```

* **Identity** (`services/identity/oauth.py` + routes in `main.py`):
  `POST /api/oauth/authorize` (needs the caller's API key; issues a 60-second
  single-use code bound to client_id + S256 challenge), `POST /api/oauth/token`
  (form-encoded; redeems the code with the PKCE verifier; returns a 15-minute
  HS256 JWT), `GET /api/oauth/userinfo` (Bearer; `username`, `is_admin`,
  display `name`). The user's API key is never handed to a client; every
  client is public and proves the flow with PKCE. Every refusal is audited
  (`oauth.*` events) and counted (per-IP on the token endpoint).
* **HomeHub** (`services/homehub/ha_auth_sso.py` + `ha_auth_api.py`): when
  Identity and the Jarvis UI are configured and the `jarvis_identity` provider
  is active, `GET /auth/authorize` redirects to the Jarvis UI instead of
  showing the hub's password page; `/auth/sso/callback` completes the exchange
  and finishes the app's flow. The HA-compatible `/auth/*` endpoints, the
  fallback login page, local passwords and the loopback behaviour are all
  unchanged — SSO only ever *adds* a path.
* **Gateway** (`services/gateway/main.py`): `POST /api/oauth/authorize`
  (proxy; forwards the caller's own key), and admin-only
  `GET/POST /api/media/music-assistant/hub-link[/status]` so the UI can see
  and (re)make the Music Assistant <-> HomeHub link without ever seeing a
  token.
* **UI**: `/oauth/authorize` page (public; sends an unsigned browser to
  `/login?next=...`), the accounts card's "Home Assistant sign-in" section
  (connect/reconnect + the loopback warning), and the Music Assistant tile
  copy.

## Configuration (no secrets in the repo)

| Setting | Where | Meaning |
| --- | --- | --- |
| `OAUTH_CLIENTS_JSON` | Identity env | The client registry: `{ "<client_id>": {"name": ..., "redirect_uris": [...]} }`. Replaces the built-in defaults entirely. |
| `oauth_clients` | Identity Settings store | Same registry, stored; used when the env var is unset. |
| `OAUTH_TOKEN_SECRET` | Identity env | HS256 signing secret (>= 32 chars). Unset: generated once and persisted in the `oauth_token_secret` setting. |
| `JARVIS_UI_URL` | shared config | Where a browser reaches the Jarvis UI; HomeHub redirects there, and the `jarvis_ui` client's redirect is registered from it. |
| `IDENTITY_SVC_URL` | HomeHub env | Already existed; HomeHub calls Identity's token/userinfo endpoints there. |

Built-in defaults (no secrets, safe on a fresh install): `homehub`
(`http://homehub:8123/auth/sso/callback`, loopback, and the LAN address from
`EXECUTION_EXTERNAL_HOST`/`HOMEHUB_PORT`), `alpaca` and `curator`
(`http://127.0.0.1/oauth/callback`), `jarvis_ui` (from `JARVIS_UI_URL`).

Redirect matching is exact, with two documented exceptions: a registered entry
ending in `*` is a prefix match, and an RFC 8252 loopback registration written
without a port accepts any port.

## What deliberately did not change

`POST /api/auth/login`, API keys, sign-in rate limits and lockout,
`/api/internal/verify-password`, internal service auth, the hub's
HA-compatible `/auth/token` / `/auth/login_flow` endpoints, local Music
Assistant passwords, and the hub's own login page when SSO is unavailable.