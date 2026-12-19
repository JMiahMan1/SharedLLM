# Unified Jarvis/Identity login for HomeHub, Music Assistant, and SSO clients

## Goal
Make the Jarvis/Identity login the single human authentication source for Jarvis UI, HomeHub, and Music Assistant, with a standard SSO contract that Alpaca and Curator can consume later. Users should sign in once with their Jarvis/Identity account. Music Assistant's existing "Sign in with Home Assistant" path must work through HomeHub, and admins must be able to connect/relink and manage that from the Jarvis UI.

## Current code (verify in worktree)
- Identity login: `services/identity/main.py` `POST /api/auth/login` (~line 4400) returns `LoginResponse(api_key, username, is_admin)`. UI stores token in localStorage `jarvis_api_key` and sends `Authorization: Bearer`. Login page is `services/ui/src/pages/Login.tsx`; auth state is `services/ui/src/context/AuthContext.tsx`; routes in `services/ui/src/App.tsx`.
- Identity internal password check already exists: `POST /api/internal/verify-password` (~line 4449), internal-secret only, validates a Jarvis account password and shares `/api/auth/login` per-username failure lockout. It returns `{ok, id, username}` and issues no session/API key.
- HomeHub auth: `services/homehub/ha_auth.py` (`HAAuth`, imported HA `auth_provider.homeassistant` users, token/code/flow helpers, `ensure_person_user`, `start_flow`, `get_flow`, `drop_flow`, `create_code`, `code_grant`, `refresh_grant`) and `services/homehub/ha_auth_api.py` (routes `/auth/providers`, `POST /auth/login_flow`, `POST /auth/login_flow/{id}`, `DELETE /auth/login_flow/{id}`, `GET /auth/authorize` HTML login page, `POST /auth/token`, `POST /auth/revoke`, websocket auth). Provider is `homeassistant`.
- Music Assistant linking: `services/homehub/service_logins_api.py` has `link_music_assistant(runtime, ha, hub_url)` and `POST /hub/music_assistant/link_ha`. It finds MA `hass` provider, creates/refreshes dedicated service user/token `MA_USER=Music Assistant`, `MA_CLIENT=music_assistant_ha_plugin`, reconfigures MA provider via `config/providers/reconfigure` and submits `{url: hub_url, token, verify_ssl: False}`; revokes old token on relink; never returns/logs token. `default_hub_url()` prefers `HOMEHUB_EXTERNAL_URL`, then `http://{EXECUTION_EXTERNAL_HOST}:{HOMEHUB_PORT:-8123}`, then `HOMEHUB_LOCAL_URL`, else loopback. Loopback adds `browser_signin` warning (use local MA passwords). No gateway proxy or Jarvis UI action currently exposes link_ha.
- MA accounts already exist: `services/homehub/music_assistant_server.py` provisions per-user accounts (role `user`, random unknown password, scoped provider_filter, long-lived `Jarvis` token, per-user ABS provider), `list_accounts`, `set_password`; `services/homehub/ma_users.py` reconcile; gateway routes `GET /api/media/music-assistant/users` and `POST /api/media/music-assistant/users/password`; UI `MusicAssistantUsersCard.tsx`, `MusicAssistantAccountsSection.tsx`, `MusicAssistantTile.tsx`.
- MA standalone UI/API is configured by HomeHub's `music_assistant` entry; UI logins use MA `homeassistant` auth provider (advertised "Sign in with Home Assistant") or local MA password fallback. See `services/homehub/MUSIC_ASSISTANT.md`.
- Alpaca/Curator auth (outside this repo but for SSO contract): Alpaca Flask `web/app.py` uses session login `/login` plus LAN bypass and API key; Curator `curator/server.py` uses `Authorization: Bearer <CURATOR_TOKEN>` for API endpoints except `/health`. Existing automation/CLI/service tokens must keep working.

## Required behavior

### 1. Identity becomes the SSO / IdP for browsers and relying parties
Add a small, standard OAuth2 authorization-code + PKCE flow to Identity (or a shared auth module exposed through Identity/gateway):
- Authorization endpoint usable by the Jarvis UI: Jarvis UI gets a route (e.g. `/oauth/authorize`) that preserves the full query in `/login?next=...` if not logged in, and after login uses the existing Bearer API key to obtain authorization code for the validated `client_id` and exact `redirect_uri`. Avoid duplicate login prompts.
- Token endpoint exchanging authorization code + PKCE verifier for a short-lived access token (signed JWT or opaque token with introspection/userinfo), plus `GET /api/oauth/userinfo` (or equivalent) that returns at least `username`, `is_admin`, and display name. Do not hand third-party clients the user's long-lived Identity API key. Do not include secrets in redirects.
- Client registry configurable without committing secrets: configured client IDs and allowed redirect URIs for at least `homehub`, `alpaca`, and `curator` (and any internal UI flow). Public clients use PKCE; validate exact redirect_uri, client_id, state; single-use short-lived codes; CSRF/state protection; audit sign-in/linking; safe defaults; clear errors. Document the contract in a new doc (e.g. `docs/UNIFIED_LOGIN.md`) and link it from relevant docs.
- Preserve existing `/api/auth/login`, API key behavior, rate limits, `/api/internal/verify-password`, and internal service auth.

### 2. HomeHub auth delegates to Jarvis/Identity login
- Keep HomeHub's HA-compatible `/auth/*` endpoints (MA depends on them), but stop requiring a separate HomeHub-only password prompt when SSO is available.
- Make HomeHub `/auth/authorize` / login flow use the Identity/Jarvis login session: redirect unauthenticated browser to the Jarvis login/OAuth flow with state/return handling; after Identity authentication, complete the HA-compatible flow and issue the MA auth code/token without a second password prompt. Map the authenticated Identity username to the HomeHub auth user (`ensure_person_user` or equivalent) and to the provisioned Music Assistant account username.
- Preserve HA-compatible flows for existing clients and tests; keep HomeHub's imported-HA local auth/HTML page as fallback when Identity SSO is unavailable/not configured or for loopback/local fallback. If a short-lived cookie/session is used by HomeHub after callback, make it HttpOnly/Secure/SameSite with strict scope/expiry; never expose tokens in URLs/logs.
- Ensure local MA password fallback remains available if the Hub URL is loopback/unreachable.

### 3. Expose Music Assistant sign-in linking and management in Jarvis UI/gateway
- Add admin-only gateway proxy endpoint(s) for HomeHub `/hub/music_assistant/link_ha` (and status if useful), using a browser-reachable HomeHub external URL. Do not return/log service tokens; surface `browser_signin`/loopback warnings clearly.
- Update Integrations > Music Assistant admin UI (`MusicAssistantUsersCard.tsx`/`MusicAssistantAccountsSection.tsx` as appropriate) with an action to connect/relink Music Assistant sign-in through HomeHub and show its current state. Keep existing account list, role/enabled display and password controls working; add clear copy that "Sign in with Home Assistant" now routes through Jarvis/HomeHub.
- Update personal `MusicAssistantTile.tsx` copy/behavior as needed so users understand they sign in with Jarvis/HomeHub, while own-server/local-password fallback remains.
- Existing per-user MA account provisioning/reconcile and ABS provider isolation must continue working; add any missing mapping so an Identity user who signs into MA via Home Assistant lands on their own provisioned MA account.

### 4. Tests and docs
- Hermetic pytest tests for Identity OAuth/PKCE/state/client validation/token/userinfo/no-secret-leaks and existing login/internal verify tests unchanged.
- HomeHub tests for: HA-compatible flow still works, Jarvis/Identity login redirect/delegation with mocked Identity, username mapping to Hub/MA account, fallback behavior, no open redirect, cookie attrs if any, link_music_assistant external URL vs loopback warning, gateway endpoint auth/admin-only, UI logic where feasible.
- UI tests for admin connect/relink states and warnings; update existing Music Assistant tests.
- Document unified login workflow and MA linking prerequisites (`HOMEHUB_EXTERNAL_URL`/browser-reachable URL), security model, local fallback, and how Alpaca/Curator will consume the OAuth contract.
- Run targeted pytest, UI tests/typecheck/lint as applicable. Use invented/generic fixtures only; no household names, real credentials, or secrets. Commit on this worktree branch with clear conventional commit message(s); do not push. Write `.curator-reports/<job_id>.json` with commit_sha, ended_because, test_counts, checklist, files_changed, remaining_issues, background_processes.

## Scope note
Do not edit Alpaca/Curator repositories in this worktree. Implement the Identity SSO contract + HomeHub/MA unified login; a follow-up Alpaca repository job will wire Alpaca/Curator UIs to this contract while preserving `CURATOR_TOKEN` CLI/service automation.
