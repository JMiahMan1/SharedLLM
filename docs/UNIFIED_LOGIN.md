# Unified login: Jarvis as the household's identity provider

One sign-in for the whole house. Jarvis issues short-lived OAuth2/OIDC
authorization codes: public clients use PKCE (S256), confidential OIDC clients
authenticate with a server-side secret (and may use PKCE too). HomeHub
delegates its "sign in with Home Assistant" flow to Jarvis, Music Assistant
ends up served by a login the person never has to type twice, and MailCow can
use Identity as its `generic-oidc` provider. Nothing long-lived ever leaves
Jarvis, and no secret is ever placed in a redirect.

## The shape of it

```
browser -> HomeHub /auth/authorize          (the app's HA login flow starts)
        -> 302 Jarvis UI /oauth/authorize    (only when Jarvis SSO is configured)
        -> 302 /login?next=...               (if not signed in; resumes after)
        -> POST /api/oauth/authorize         (browser's API key buys a code)
        -> 302 hub /auth/sso/callback?code   (code + state back to HomeHub)
HomeHub -> POST Identity /api/oauth/token    (code + PKCE verifier + redirect_uri -> 15-min JWT + refresh/id tokens as applicable)
         -> GET  Identity /api/oauth/userinfo (who is this token?)
         -> 302 app redirect_uri?code=...    (the app's own HA code; done)
```

* **Identity** (`services/identity/oauth.py` + routes in `main.py`):
  `POST /api/oauth/authorize` (needs the caller's API key; issues a 60-second
  single-use code bound to client_id + S256 challenge + the validated
  redirect_uri), `POST /api/oauth/token` (form-encoded; redeems the code with
  the PKCE verifier **and the same redirect_uri** the code was issued for — a
  mismatch is refused; returns a 15-minute HS256 access JWT), and
  `GET /api/oauth/userinfo` (Bearer; resolves the user by the token's stable
  `uid` claim — never by a username that may since have been renamed — and
  reports `username`, `is_admin`, display `name`). A token whose account has
  been deleted gets a `401` with `Bearer error="invalid_grant"`; the token
  endpoint likewise refuses to sign a token for an account that no longer
  exists. The user's API key is never handed to a client.

  **OIDC support:** authorize accepts `response_type=code`, `scope`
  (`openid`, `profile`, `email`, `mailcow_template`), `state`, optional
  `nonce`, and optional `code_challenge`/`code_challenge_method=S256`.
  `mailcow_template` is accepted because MailCow's Generic-OIDC default scope
  requests it; unknown scopes are still refused. Public clients must always
  send a valid PKCE S256 challenge. Confidential clients authenticate at the
  token endpoint with their `client_id` and `client_secret` using HTTP Basic
  (`client_secret_basic`) or form fields (`client_secret_post`), never both;
  comparisons are constant-time, and missing, wrong, or malformed credentials
  get a safe `401 invalid_client` without echoing either the secret or the
  Authorization header. Confidential clients may use PKCE optionally, or
  require it with `pkce_required: true`; PKCE is verified whenever the issued
  code carries a challenge. A successful token response always includes
  `access_token`, `token_type: "Bearer"`, and `expires_in`; when `openid` was
  requested it also includes a signed HS256 `id_token` with `iss` (the
  configured issuer URL), `sub` (the user's stable numeric Identity id),
  `aud` (client_id), `iat`, `exp`, and `nonce` when supplied. `profile` adds
  `name` and `preferred_username`; `email` adds `email` and
  `email_verified: true`. An `email` claim is issued only when the account's
  stored `email` is non-empty and unique across Identity users
  (case-insensitively); a missing or shared email is refused with a clear
  `invalid_request`/userinfo error instead of linking the wrong mailbox.
  `mailcow_template` adds a `mailcow_template` claim to the access token,
  `id_token`, and userinfo when that scope was requested. The template value
  is configurable per OAuth client (`mailcow_template` in the client registry),
  then `OAUTH_MAILCOW_TEMPLATE`, then the `oauth_mailcow_template` GlobalSetting,
  then the documented safe default `default`. The user profile (`UserCreate`,
  `UserUpdate`, `UserRead`), `POST /api/users`, `PATCH /api/users/me`,
  `PATCH /api/users/{username}`, and the `user.email` schema migration support
  storing this address. For legacy requests with no OIDC scopes, the
  access-token claims (`iss: "jarvis-identity"`, `sub` = username, `uid`,
  `name`, `is_admin`) and userinfo response remain unchanged, so existing
  HomeHub/Music Assistant/Curator/Alpaca/Jarvis UI flows keep working.

  **Refresh tokens:** OIDC and confidential-client token exchanges also return
  a `refresh_token` (token response fields are League GenericProvider
  compatible: `access_token`, `token_type`, `expires_in`, `refresh_token`,
  `scope`, `id_token` when present). Refresh tokens are stored only as a
  SHA-256 hash in Identity's SQLite schema with client, user, granted scopes,
  expiry, family, and rotation state. `grant_type=refresh_token` requires the
  same confidential-client authentication (Basic or form) as code exchange;
  public clients refresh without a secret. A refresh token is single-use: a
  successful refresh rotates it within the same family and returns fresh
  access/id tokens with preserved claims and scopes. A replayed, revoked, or
  expired token is refused; reuse revokes the whole family. A refresh may
  narrow scope to a subset of the originally granted scope but cannot broaden
  it.

  OIDC discovery is public at `GET /.well-known/openid-configuration` and
  `GET /api/oauth/.well-known/openid-configuration` (also proxied through the
  public gateway). It advertises the configured issuer and derived endpoints:
  `{issuer}/oauth/authorize` (UI page), `{issuer}/api/oauth/token`, and
  `{issuer}/api/oauth/userinfo`, plus `response_types_supported: ["code"]`,
  `response_modes_supported: ["query"]`,
  `grant_types_supported: ["authorization_code", "refresh_token"]`,
  `scopes_supported: ["openid", "profile", "email", "mailcow_template"]`,
  `id_token_signing_alg_values_supported: ["HS256"]`,
  `token_endpoint_auth_methods_supported: ["client_secret_basic",
  "client_secret_post", "none"]`, and `code_challenge_methods_supported:
  ["S256"]`. Claims include `mailcow_template` when requested. There is no
  `jwks_uri`: tokens use the shared HS256 secret and are verified directly by
  Identity. OIDC discovery returns `404` when no issuer is configured before the
  public gateway probes it; `openid` token exchange still fails fast with a
  clear `500` when no issuer is configured. There is no hardcoded fallback
  host or address.

  Every refusal is audited (`oauth.*` events) and counted (per-IP on the token
  endpoint; the IP is the real caller's when the gateway forwards it with the
  stack's internal secret, otherwise the direct peer — same trusted mechanism
  the rest of Identity uses). Form bodies, client secrets, Basic headers, and
  signed tokens are never logged.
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
  `400`, not a `500`). The public OIDC paths are also proxied without an
  API-key gate: `POST /api/oauth/token` (raw
  `application/x-www-form-urlencoded` body forwarded verbatim, including
  HTTP Basic Authorization, preserving Identity's status, JSON/text body, and
  `Cache-Control`/`WWW-Authenticate` headers), `GET /api/oauth/userinfo`
  (Bearer Authorization passed through, same status/body/header preservation),
  and `GET /.well-known/openid-configuration` (plus
  `GET /api/oauth/.well-known/openid-configuration`) for discovery. The
  gateway forwards the caller's real IP and internal secret for the same
  trusted rate-limit attribution as authorize, and never logs token/form
  bodies, Basic headers, or client secrets. Also admin-only
  `GET/POST /api/media/music-assistant/hub-link[/status]` so the UI can see
  and (re)make the Music Assistant <-> HomeHub link without ever seeing a
  token. The hub's link status counts Music Assistant as linked **only when a
  Home Assistant provider actually points at the hub's own address** — a
  provider pointed straight at a different Home Assistant (or one whose URL
  cannot be read) is reported as not linked, and the Connect button stays
  reachable so an admin can re-point it.
* **UI**: `/oauth/authorize` page (public; sends an unsigned browser to
  `/login?next=...` with the whole request preserved; forwards
  `response_type`, `scope`, and `nonce` to Identity; keeps PKCE optional so
  confidential clients can authorize without a challenge while Identity
  enforces S256 for public clients; rejects unsupported response types and
  non-S256 methods locally; only ever redirects to the `redirect_uri` the
  server validated and returned — never to one from the query string, and
  only to `http:`/`https:` targets), the accounts card's "Home Assistant
  sign-in" section (connect/reconnect + the loopback warning + the reason SSO
  is unavailable), and the Music Assistant tile copy.

## Configuration (no secrets in the repo)

| Setting | Where | Meaning |
| --- | --- | --- |
| `OAUTH_CLIENTS_JSON` | Identity env | The client registry: `{ "<client_id>": {"name": ..., "redirect_uris": [...], "client_secret": "...", "confidential": true, "pkce_required": false} }`. `client_secret`/`confidential`/`pkce_required` are optional; `client_secret` opts into a confidential client and must never be committed, logged, or returned. Replaces the built-in defaults entirely. |
| `oauth_clients` | Identity Settings store | Same registry, stored; used when the env var is unset. |
| `OAUTH_TOKEN_SECRET` | Identity env | HS256 signing secret used for both access tokens and OIDC `id_token` (>= 32 chars). Unset: generated once (under a lock, so concurrent first requests cannot race duplicate rows) and persisted in the `oauth_token_secret` setting. |
| `OAUTH_ISSUER_URL` | Identity env | Public base URL of this Jarvis Identity deployment, with no trailing path beyond the deployment base (e.g. `https://jarvis.example.test`). Used as the OIDC `iss` and to derive the discovery document's `authorization_endpoint`, `token_endpoint`, and `userinfo_endpoint`. No hardcoded default or host fallback: discovery and `openid` token exchange fail clearly when unset. |
| `oauth_issuer_url` | Identity Settings store | Stored fallback for `OAUTH_ISSUER_URL`, same meaning and URL validation. |
| `JARVIS_UI_URL` | shared config (Identity + HomeHub) | Where a browser reaches the Jarvis UI; HomeHub redirects there, and the `jarvis_ui` client's redirect is registered from it. When unset it falls back to `JARVIS_HOST` — the operator-configured public address of Jarvis, the same origin that serves the UI. It is never derived from a request header. If neither is set, the hub keeps its local password form only and the hub's link status reports why. |
| `IDENTITY_SVC_URL` | HomeHub env/config | Already existed; HomeHub calls Identity's token/userinfo endpoints there. |

Client registry rules: an entry with a non-empty `client_secret` is
confidential (`confidential` may be set explicitly but is inferred from the
secret); a confidential client without a secret, or a public client carrying a
secret, is rejected when the registry loads without echoing the value. Public
clients (the built-in defaults and entries without a secret) always require
PKCE S256; `pkce_required: false` is rejected for a public client. A
confidential client defaults to optional PKCE and may set
`pkce_required: true` to enforce it. `client_secret` is stripped from all
responses, audits, and logs.

Built-in defaults (no secrets, public PKCE clients, safe on a fresh install):
`homehub`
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

## MailCow/SOGo (full OIDC SSO through `generic-oidc`)

The same Identity service is the user/auth authority for the Jarvis Mail
platform. **Full Jarvis Identity OIDC SSO through MailCow `generic-oidc`** is
the implemented path, not local-login-only. Register MailCow as a confidential
OIDC client (server-side secret only, never committed or logged; optional
PKCE; redirect URI set to the MailCow OIDC callback):

```json
{
  "<mailcow-client-id>": {
    "name": "MailCow",
    "redirect_uris": ["<mailcow-oidc-callback-uri>"],
    "client_secret": "<server-side secret>",
    "confidential": true,
    "pkce_required": false
  }
}
```

Point `OAUTH_ISSUER_URL` (or `oauth_issuer_url`) at the public Jarvis base URL
and configure MailCow `generic-oidc` with the discovery URL/issuer,
client id/secret, and scopes `openid profile email mailcow_template` (MailCow's
default). MailCow uses the standard `/api/oauth/authorize` flow via the UI
`/oauth/authorize` page and exchanges at `/api/oauth/token` on the public
gateway. Identity returns `id_token` + `access_token` and a `refresh_token`
(for OIDC/confidential flows) with stable `sub`, unique `email`, and the
`mailcow_template` claim when that scope is requested; the account must have a
non-empty, unique email in Identity before it can receive `email` claims.
Refresh tokens are rotated on use and stored only as hashes.

Rollout is staged to avoid lockout: configure MailCow `generic-oidc` with
force-SSO off, verify the discovery/authorize/token/userinfo flow with a test
mailbox, then switch real mailboxes while preserving their local SQL
password/credential record. Rollback switches the auth source back to local
MailCow auth; local mailbox passwords and IMAP/SMTP app passwords are not
removed or replaced by SSO. Do not enable forced SSO until the full flow and
rollback path are verified. See [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md)
for the full plan.

## What deliberately did not change

`POST /api/auth/login`, API keys, sign-in rate limits and lockout,
`/api/internal/verify-password`, internal service auth, the hub's
HA-compatible `/auth/token` / `/auth/login_flow` endpoints, local Music
Assistant passwords, and the hub's own login page when SSO is unavailable.
