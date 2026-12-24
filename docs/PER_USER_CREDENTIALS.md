# Per-User Credentials (and Shared Credentials)

Every person gets their own Home Assistant, Music Assistant, Audiobookshelf and
Nextcloud credentials. Nobody inherits another person's credentials by accident,
and nothing falls back to a global admin account at request time.

Implemented 2026-09-28. The API lives in `services/identity`; the enforcement
points are described at the bottom.

## The rule

1. **A user's own credentials always win.** If you configured a service
   yourself, that is what Jarvis uses for you, every time.
2. **The system default user owns the shared credentials.** That is the account
   named `default` (or whatever it has been renamed to), typically displayed as
   "User 1". Identity identifies it by `is_system_default`, falling back to
   `id == 1` and then `username == "default"` for older rows, so renaming the
   account keeps working.
3. **Music Assistant and Audiobookshelf fall back to the household default.**
   A person's own usable login always wins (for Audiobookshelf, their saved
   key or username/password, with a missing URL filled from the household
   default). Without a usable login of their own, Identity falls back to the
   system default user's Music Assistant or Audiobookshelf login automatically;
   no admin grant is required for that fallback.
4. **Other services need a grant to borrow shared credentials.** For Home
   Assistant and Nextcloud (and any other service not listed in rule 3), no
   grant means unconfigured: the caller gets an error naming the user and the
   service rather than the default user's account.
5. **Grants are revocable and recorded.** Each grant stores who granted it,
   when, and an optional note. Emptying the list deletes the grant. Deleting a
   user deletes their grant, so a re-created account starts clean.
6. **Skylight is different on purpose.** It is a household system integration
   (one account for the whole house), so it is not part of the per-service
   grant list. Execution always logs in with the system default user's
   `skylight_email` / `skylight_pass` (`_get_skylight_session`); a user's own
   Skylight credentials are **not** used. Per user, only `skylight_enabled`
   matters (turn the integration off for that person), and the username is
   used to filter chores by assignee.

7. **The household account holds copies.** Speakers and wall displays that do
   not recognise who is asking act as `household`, an account with copies of
   the default user's shared logins that follow it when they change. What it
   may do with them is limited by its role: see
   [the household account](ROLES.md#the-household-account).

## What a caller sees

`POST /api/resolve` returns the credentials plus two new fields:

- `credential_sources`: one entry per service: `own` (the user configured it),
  `granted` (borrowed from the system default under a grant), `shared` (the
  service is shared by design, e.g. Skylight) or `absent` (not configured and
  not granted).
- `shared_credential_owner`: the username whose credentials are being borrowed,
  when a grant was actually used.

## API

| Endpoint | Who | What |
|---|---|---|
| `GET /api/users/{username}/credential-shares` | the user themselves, or an admin | the granted services, plus `granted_by` / `granted_at` / `note` / `shared_owner` |
| `PUT /api/users/{username}/credential-shares` | admin only | `{"services": [...], "note": "..."}`; an empty list revokes everything |

Unknown usernames give a 404, an unknown service name gives a 400 that lists the
valid keys, and a non-admin write gives a 403. The gateway proxies both routes
(`GET`/`PUT /api/users/{username}/credential-shares`) so the UI can reach them.

## Where the old behavior was removed

- **Identity** no longer substitutes the system default user's Music Assistant
  credentials for everyone (`use_admin_mass_url` / `use_admin_mass_token` are
  gone); the loop in `/api/resolve` resolves each service through
  `_resolve_service_creds`, `_resolve_audiobookshelf_creds`, and
  `_resolve_music_assistant_locked` and records the source. Music Assistant
  credentials may still be provisioned per person; household fallback is used
  when provisioning or their own login is unavailable, and Audiobookshelf uses
  the household default only when the person has no usable login of their own.
- **Execution** never borrows. `ServiceNotConfiguredError` is raised by
  `_resolve_mass_ha_creds` and turned into a `status: FAILURE` response that
  names the user, instead of an empty `SUCCESS` with no playlists. The
  announce, entity-search and `/discovery/*` endpoints no longer fall back to
  `resolve_first_user()`; `/discovery/*` take explicit `ha_url` / `ha_token`
  query parameters from the gateway.
- **The gateway** passes the caller's own HA credentials to `/discovery/entities`
  and reports `status: FAILURE` for a user with no Home Assistant configured.
- The execution `UserContext` schema now carries `mass_url` / `mass_token`;
  they used to be dropped by `extra="ignore"`, which is why execution had to
  re-resolve identity for every MA call.

## UI

- **Settings → Accounts & Integrations** (`/identity`): every configured service (Home Assistant, Music
  Assistant, Audiobookshelf, Nextcloud) shows a "Shared Service Access" card:
  the four per-service toggles, who granted them and when, and an optional note.
  Admins can toggle; everyone else sees their current grants read-only. There is
  also a new Music Assistant tile and an Audiobookshelf API-key field.
- **Admin → Users & Devices**: each user row has a "Shared service access"
  button that opens the same editor for that user.

The old "Data Sharing Rule (RAG)" toggle was removed: it posted a
`share_with_all` field that no backend model or schema accepted, so it silently
did nothing. The grants above replace it with something that actually works.

## Testing a service

`POST /api/auth/test-connection` covers Music Assistant and Audiobookshelf API
keys now:

- **Music Assistant** (token only): one JSON-RPC read to `{mass_url}/api` with
  `Authorization: Bearer {mass_token}`. MA 2.10.4 answers 401 for a bad token,
  so this proves both reachability and the token.
- **Audiobookshelf** with an API key: `GET {abs_url}/api/me` with the key as a
  Bearer token (401 for a bad key). With only a username/password it posts to
  the root `/login` (`/api/login` answers 401).

Both were verified against the live services on 2026-09-28.

## The Music Assistant exchange

The token flow covers Music Assistant too: `POST /api/users/{username}/service-token`
with `service: "music_assistant"` (`_TOKEN_EXCHANGES` in `services/identity/main.py`).
Music Assistant keeps only a hash of a password, so there is nothing to trade one
for: like Nextcloud's app password, the exchange needs no password at all. The
hub's admin connection makes the person's own account on the household server
(with a random password nobody knows) and mints its long-lived token, which
Identity stores encrypted; the account's Audiobookshelf provider is scoped right
away, as in onboarding. The exchange never lands on the household-default login:
with no household Music Assistant it fails loudly (502). It refuses the household
(default) account, test accounts, and people with their own MA server -- the
latter add that server's token in Accounts & Integrations, because the household
hub can only issue tokens for the household server.

## Still open

- No structured audit log for grants beyond `granted_by` / `granted_at` (see
  the "Current Gaps" section in `services/identity/README.md`).
- `seed.py` re-fills the `default` user's blank credentials from `.env` on every
  startup, so "clear the shared credentials" is undone by a restart. The
  backfill is also keyed on `username == "default"`, so it stops working if that
  account is renamed.
- A person with their own Music Assistant server (`mass_url`) still configures
  it by pasting a token: the household hub cannot issue tokens for a
  third-party server.
