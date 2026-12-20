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
HomeHub -> POST Identity /api/oauth/token    (code + PKCE verifier + redirect_uri -> 15-min JWT)
         -> GET  Identity /api/oauth/userinfo (who is this token?)
         -> 302 app redirect_uri?code=...    (the app's own HA code; done)
```

* **Identity** (`services/identity/oauth.py` + routes in `main.py`):
  `POST /api/oauth/authorize` (needs the caller's API key; issues a 60-second
  single-use code bound to client_id + S256 challenge + the validated
  redirect_uri), `POST /api/oauth/token` (form-encoded; redeems the code with
  the PKCE verifier **and the same redirect_uri** the code was issued for — a
  mismatch is refused; returns a 15-minute HS256 JWT), `GET /api/oauth/userinfo`
  (Bearer; resolves the user by the token's stable `uid` claim — never by a
  username that may since have been renamed — and reports `username`,
  `is_admin`, display `name`). A token whose account has been deleted gets a
  `401` with `Bearer error="invalid_grant"`; the token endpoint likewise refuses
  to sign a token for an account that no longer exists. The user's API key is
  never handed to a client; every client is public and proves the flow with
  PKCE (strict ASCII verifier; a code is never issued without a challenge).
  Every refusal is audited (`oauth.*` events) and counted (per-IP on the token
  endpoint; the IP is the real caller's when the gateway forwards it with the
  stack's internal secret, otherwise the direct peer — same trusted mechanism
  the rest of Identity uses).
* **HomeHub** (`services/homehub/ha_auth_sso.py` + `ha_auth_api.py`): when
  Identity and the Jarvis UI are configured and the `jarvis_identity` provider
  is active, `GET /auth/authorize` redirects to the Jarvis UI instead of
  showing the hub's password page; `/auth/sso/callback` completes the exchange
  and finishes the app's flow. The first sign-in provisions a **new** hub user
  carrying an explicit `jarvis_identity` provider link keyed by Identity's
  stable uid — it never adopts or reuses an unrelated local account that
  happens to share the username, and it is created without a password
  credential (a duplicate one would shadow local password logins). Admin
  rights are not carried on that first sign-in; the next provider sync matches
  the link by uid and applies Identity's admin policy. A linked account the
  provider reports as disabled is refused, not silently re-provisioned. When
  SSO is configured but cannot be used, the hub's link status says exactly why
  (`sso_reason`). The HA-compatible `/auth/*` endpoints, the fallback login
  page, local passwords and the loopback behaviour are all unchanged — SSO
  only ever *adds* a path.
* **Gateway** (`services/gateway/main.py`): `POST /api/oauth/authorize`
  (proxy; forwards the caller's own key and, like the other Identity proxies,
  the caller's real IP under the internal secret; a malformed JSON body is a
  `400`, not a `500`), and admin-only
  `GET/POST /api/media/music-assistant/hub-link[/status]` so the UI can see
  and (re)make the Music Assistant <-> HomeHub link without ever seeing a
  token. The hub's link status counts Music Assistant as linked **only when a
  Home Assistant provider actually points at the hub's own address** — a
  provider pointed straight at a different Home Assistant (or one whose URL
  cannot be read) is reported as not linked, and the Connect button stays
  reachable so an admin can re-point it.
* **UI**: `/oauth/authorize` page (public; sends an unsigned browser to
  `/login?next=...`; only ever redirects to the `redirect_uri` the server
  validated and returned — never to one from the query string, and only to
  `http:`/`https:` targets), the accounts card's "Home Assistant sign-in"
  section (connect/reconnect + the loopback warning + the reason SSO is
  unavailable), and the Music Assistant tile copy.

## Configuration (no secrets in the repo)

| Setting | Where | Meaning |
| --- | --- | --- |
| `OAUTH_CLIENTS_JSON` | Identity env | The client registry: `{ "<client_id>": {"name": ..., "redirect_uris": [...]} }`. Replaces the built-in defaults entirely. |
| `oauth_clients` | Identity Settings store | Same registry, stored; used when the env var is unset. |
| `OAUTH_TOKEN_SECRET` | Identity env | HS256 signing secret (>= 32 chars). Unset: generated once (under a lock, so concurrent first requests cannot race duplicate rows) and persisted in the `oauth_token_secret` setting. |
| `JARVIS_UI_URL` | shared config (Identity + HomeHub) | Where a browser reaches the Jarvis UI; HomeHub redirects there, and the `jarvis_ui` client's redirect is registered from it. When unset it falls back to `JARVIS_HOST` — the operator-configured public address of Jarvis, the same origin that serves the UI. It is never derived from a request header. If neither is set, the hub keeps its local password form only and the hub's link status reports why. |
| `IDENTITY_SVC_URL` | HomeHub env/config | Already existed; HomeHub calls Identity's token/userinfo endpoints there. |

Built-in defaults (no secrets, safe on a fresh install): `homehub`
(`http://homehub:8123/auth/sso/callback`, loopback, and **whatever
`services/hub_url.py` derives as the hub's own address** — the same
`HOMEHUB_EXTERNAL_URL` / `EXECUTION_EXTERNAL_HOST`+`HOMEHUB_PORT` /
`HOMEHUB_LOCAL_URL` chain the hub uses to build its own callback, so the
registered redirect and the redirect actually sent can never drift apart),
`alpaca` and `curator` (`http://127.0.0.1/oauth/callback`), `jarvis_ui` (from
`JARVIS_UI_URL`, falling back to `JARVIS_HOST`).

Redirect matching is exact, with two documented exceptions:

* A registered entry ending in `*` widens **only the path** of one complete
  `http(s)` origin: the candidate must have the identical scheme, hostname and
  port. `https://hub.example.test/prefix*` matches
  `https://hub.example.test/prefix/more`; `https://host*` can never reach
  `https://host.evil` (and a registry entry whose `*` does not extend a
  complete origin is rejected when the registry loads, not merely at match
  time).
* An RFC 8252 loopback registration written without a port accepts any port.

## MailCow/SOGo (planned; full OIDC SSO chosen)

The same Identity OAuth2 foundation is the user/auth authority for the Jarvis
Mail platform: link existing MailCow accounts to Identity users and store
provider credentials encrypted in Identity.

Chosen path (2026-12-20): **full Jarvis Identity OIDC SSO through MailCow
`generic-oidc`**, not local-login-only. MailCow/SOGo currently uses local
mailbox-password auth and supports `generic-oidc`, `keycloak`, and `ldap` as
external identity providers.

Identity's current OAuth2 flow is optimized for public PKCE clients (HomeHub,
Music Assistant, Curator, Alpaca). To act as an OIDC provider for MailCow it
also needs:

- confidential-client registration with a client secret (server-side config
  only, never committed or logged) and optional PKCE;
- standards-compatible authorization-code exchange returning an `id_token`
  plus access token, with `nonce` support;
- userinfo/ID-token claims MailCow requires: stable unique `sub`, unique
  email, display name/username, and configured scope handling;
- gateway/public exposure for token/userinfo endpoints and an authorize page
  that carries the full request through sign-in.

Rollout is staged to avoid lockout: configure MailCow `generic-oidc` with
force-SSO off, verify with a test mailbox, then switch existing mailboxes while
preserving their local SQL password; rollback switches auth source back to
local MailCow auth. IMAP/SMTP continue to use mailbox/app passwords; no forced
SSO until the full flow is verified. See
[MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md) for the full plan.

## What deliberately did not change

`POST /api/auth/login`, API keys, sign-in rate limits and lockout,
`/api/internal/verify-password`, internal service auth, the hub's
HA-compatible `/auth/token` / `/auth/login_flow` endpoints, local Music
Assistant passwords, and the hub's own login page when SSO is unavailable.
