# Task: Fix all review findings for unified Jarvis/Identity login

Work on the current branch in `/app/data/curator/worktrees/SharedLLM-unified-auth`.
Current HEAD is `c30757548` (brief commit), code commit `38b40936b`
("feat(auth): unified login — Jarvis as OAuth2 identity provider, HomeHub SSO,
MA hub-link"), base `b9c75fad0`. Keep the existing commits and build fixes on
top of HEAD; do not rewrite history or push.

A deep manual review found these issues. Fix ALL of them and look for any
additional security, correctness, UX, config, concurrency or test issues in the
unified-auth change.

## Blocking / High
1. **JARVIS_UI_URL missing / SSO silently disabled in deployment.**
   `SSOManager.available()` requires `ui_url`, and `oauth.default_clients()`
   leaves the `jarvis_ui` redirect list empty when `JARVIS_UI_URL` is unset.
   HomeHub/Identity `.205` env and Identity `globalsetting` have no
   `JARVIS_UI_URL`, so `/auth/authorize` always silently falls back to the
   legacy login page. Add deployment config plumbing/documentation (env/compose
   and shared runtime setting), clear status/health reporting when unavailable,
   and a safe deterministic fallback/derivation if appropriate. Add tests for
   unset/configured values. Never silently pretend SSO is available.
2. **HomeHub default redirect URI mismatch.**
   `oauth.default_clients()` registers only `http://homehub:8123/...`,
   `http://127.0.0.1:8123/...`, and
   `http://{EXECUTION_EXTERNAL_HOST}:{HOMEHUB_PORT}/...`, while
   `service_logins_api.default_hub_url()` prefers `HOMEHUB_EXTERNAL_URL` then
   `HOMEHUB_LOCAL_URL`. When either is configured differently, authorize fails
   redirect_uri validation and HomeHub silently falls back. Derive the default
   HomeHub callback from the same shared helper/source of truth and test all
   env combinations (external URL, local URL, LAN host/port, loopback).
3. **Userinfo/token stale/deleted admin bug.**
   `/api/oauth/userinfo` looks up the user by username (`sub`) instead of the
   `uid` claim. Renamed users return stale username/name/is_admin; deleted users
   fall back to the JWT's old `is_admin` claim. Token issuance also still signs
   an empty-subject token when the user was deleted or inactive at redemption.
   Look up by `uid`, reject missing/inactive users (401/400 invalid_grant as
   appropriate), and add tests for rename, de-admin and delete between authorize
   and token/userinfo.

## Medium
4. **OAuth redirect_uri binding.** `CodeStore` and `/api/oauth/token` ignore
   `redirect_uri` even though `/api/oauth/authorize` accepts it. Store the
   validated redirect_uri with the authorization code and require/validate the
   matching `redirect_uri` at token exchange (OAuth 2.1/security binding), with
   tests for mismatch/missing.
5. **MA hub-link status is misleading.** HomeHub
   `GET /hub/music_assistant/link_ha/status` marks `connected` true when any
   Music Assistant provider with domain `hass` exists, even if it still points
   directly at Home Assistant rather than this hub_url. Check the actual
   provider URL/instance target against the hub URL (normalize safely), expose
   accurate state, and update UI copy/tests. Keep token redaction exact. Also
   let admins retry Connect even when the status query fails, and test the
   direct-HA, linked-to-hub, unavailable and loopback cases.
6. **Account mapping / collision / admin handling.** In
   `homehub/ha_auth_sso.py`, `_map_user` falls back to
   `ensure_person_user(username, is_admin=False)`, which can reuse an existing
   local HomeHub person credential with the same username, silently taking over
   that account; it creates no explicit `jarvis_identity` provider link. The
   existing `jarvis_identity` sync maps Identity admins/parents to hub admin
   groups, while `_map_user` docs claim admin is not carried; first-login
   fallback users are created non-admin and later sync (`matched`) does not
   update `group_ids` though it sets `entity_access=None`. Align SSO mapping
   with explicit provider link/sync or create a collision-safe new user; never
   inherit an unrelated local user/admin/owner; clarify admin policy and add
   tests for username collision with local admin/person, linked/disabled users,
   Identity admin, and post-sync behavior.
7. **Wildcard redirect URI security.** `match_redirect_uri` accepts any entry
   ending in `*` as a raw prefix (`https://host*` could match attacker
   `https://host.evil`). Restrict wildcard matching to a validated same-origin
   path prefix (or reject dangerous patterns at config load) and test hostile
   suffixes and loopback/query edge cases.

## Low / correctness / hardening
8. **OAuthAuthorize UI fallback.** In `OAuthAuthorize.tsx`, require the
   server-returned validated `redirect_uri`; never fall back to raw query
   `redirectUri`, and enforce http/https before redirect. Handle malformed
   response URLs safely. Add tests for missing/malformed redirect_uri and
   non-S256/unsupported flows. Review `inAppPath` against control-character and
   percent-encoded open-redirect edge cases.
9. **PKCE strictness.** `verify_pkce_s256` uses
   `verifier.encode("ascii", "ignore")` (drops non-ASCII instead of rejecting);
   `verify_challenge_shape` uses `str.isalnum()` accepting Unicode. Use strict
   ASCII validation. Require a non-null challenge in `CodeStore.issue` or avoid
   any PKCE-skip path (defense in depth), and test Unicode/non-ASCII/None cases.
10. **Hardening / tests.**
    - Lock/upsert `token_secret` first-use so concurrent requests cannot race
      duplicate GlobalSetting rows; avoid side-effect commits during GET
      userinfo if feasible.
    - Token endpoint rate limit uses `request.client.host`; behind gateway this
      may be the gateway IP. Use the trusted client-IP mechanism consistent with
      existing login rate limiting and test it. Also audit/limit duplicate-form
      parameter errors.
    - JWT verify: enforce `aud`, use `exp <= now`, validate issuer/alg; add tests
      where expiry is tested with a *valid* signature (current expiry test uses
      forged signature so it does not prove expiry).
    - `ha_auth_api` should use runtime config (`services.config.runtime_value`)
      for `IDENTITY_SVC_URL` rather than `os.getenv` only.
    - Gateway `/api/oauth/authorize` should return 400 for malformed JSON rather
      than 500.
    - Fix missing trailing newlines in new docs/source files.
    - Add missing tests: registered wrong client, renamed/deleted/de-admin
      userinfo, redirect_uri token binding, default env mismatch cases,
      GlobalSetting client registry precedence/invalid entries, rate-limit/audit
      /no-secret checks, malformed authorize JSON, duplicate OAuth params, body
      size limit, challenge=None, account collision, UI missing-response redirect,
      hub-link status direct-HA case.

## Constraints
- Hermetic tests only; invent generic users/accounts; no real household,
  personal or credential data, no secrets in code/docs/tests/logs.
- Preserve existing `/api/auth/login`, API keys, rate limits,
  `/api/internal/verify-password`, local HA auth flow, local Music Assistant
  password fallback and legacy UI behavior.
- Commit fixes on branch `microservices` with clear conventional message(s);
  do not push. Write `.curator-reports/<job_id>.json` with commit_sha,
  ended_because, test counts, files changed and remaining issues.
- Run relevant targeted tests, ruff, typecheck/lint and report any failures.
