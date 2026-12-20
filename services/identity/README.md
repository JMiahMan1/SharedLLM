# Identity Service

The Identity service is the credential and caller-resolution authority for the
SharedLLM stack.

It owns the user database, decrypts stored credentials for internal callers,
and resolves a request into a concrete user context that downstream services
can trust.

## What It Does Today

- stores user records in SQLite
- encrypts HA, Nextcloud, GitHub, GitLab, and Audiobookshelf secrets at rest
- resolves callers by `voice_id`, `rag_user`, `device_id`, or system-default
  fallback
- returns decrypted service credentials to trusted internal callers
- exposes CRUD APIs for users and device assignments
- stores a DB-backed `is_admin` flag for policy decisions in other services
- exposes an internal admin endpoint to promote or demote a user in the DB

## Service Schematic

```mermaid
flowchart TD
    Gateway[Gateway / Internal Service] -->|POST /api/resolve| Identity
    WorkspaceRuntime[Workspace Runtime] -->|POST /api/resolve| Identity
    Identity --> SQLite[(identity.db)]
    Identity --> Crypto[Fernet encryption/decryption]
    Identity --> Response[Resolved user context + decrypted credentials]
```

## Resolution Flow

```mermaid
flowchart TD
    Start[Resolve request] --> Voice{voice_id?}
    Voice -->|yes| VoiceMatch[Match username from voice_id]
    Voice -->|no| Rag{rag_user?}
    Rag -->|yes| RagMatch[Match username from rag_user]
    Rag -->|no| Device{device_id?}
    Device -->|yes| DeviceMatch[Lookup DeviceAssignment]
    Device -->|no| Default[Use system default user]
    VoiceMatch --> Build[Build resolved credential payload]
    RagMatch --> Build
    DeviceMatch --> Build
    Default --> Build
```

## Data Model

### `User`

- `username`: stable identity key
- `display_name`: human-friendly label
- `is_admin`: DB-backed admin flag for policy decisions
- `is_system_default`: fallback identity when no caller-specific match exists
- `api_key`: optional external API key for CRUD-style user access
- `github_*` fields: optional GitHub or GitHub Enterprise credentials
- `gitlab_*` fields: optional GitLab credentials
- `*_enc` fields: encrypted secrets stored at rest

### `DeviceAssignment`

- maps a `device_id` to a `user_id`
- used when the caller is inferred from device context rather than username

## Current API Surface

- `POST /api/resolve`
  Internal-only caller resolution and credential decryption.
- `GET /api/users`
  List users with API-key auth.
- `POST /api/users`
  Create users with API-key auth.
- `DELETE /api/users/{username}`
  Delete a user with API-key auth.
- `POST /api/device-assignments`
  Create a device-to-user assignment with API-key auth.
- `GET /api/device-assignments`
  List device assignments with API-key auth.
- `DELETE /api/device-assignments/{device_id}`
  Delete a device assignment with API-key auth.
- `POST /api/admin/seed`
  Internal-only reseed from legacy `.env`.
- `POST /api/admin/users/{username}/admin`
  Internal-only DB update for admin promotion or demotion.

## Current Safety Model

- internal inter-service calls require `X-Internal-Secret`
- external CRUD APIs require bearer API-key auth
- secrets are encrypted at rest and only decrypted during trusted resolution
- the service returns identity context, but it should not be treated as a
  general-purpose secret distribution API for arbitrary callers

## Current Gaps

- account changes are recorded as structured audit events
  (`services/identity/audit.py`, `GET /api/admin/audit`,
  `GET /api/users/me/audit`), and entity-protection lock changes are among
  them (`entity_protection.lock/update/release`, see
  `docs/ENTITY_PROTECTION.md`), but credential-share grants and credential
  resolution remain application-logged only, not queryable per-user audit
  records (see `docs/PER_USER_CREDENTIALS.md`)
- workspace authorization should eventually build on DB-backed roles and audit
  trails rather than only resolved flags and service logs

## Credential Surface

The current resolved credential payload can include:

- Home Assistant: `ha_url`, `ha_token`
- Nextcloud: `nextcloud_url`, `nextcloud_user`, `nextcloud_pass`
- GitHub: `github_url`, `github_user`, `github_token`
- GitLab: `gitlab_url`, `gitlab_user`, `gitlab_token`
- Audiobookshelf: `audiobookshelf_url`, `audiobookshelf_user`,
  `audiobookshelf_pass`, `audiobookshelf_api_key`
- Music Assistant: `mass_url`, `mass_token` (token only)
- Book catalogues: `book_metadata` (Google Books / Open Library: on or off,
  order, Open Library contact email, and the Google Books API key), from
  `services/common/book_metadata.py`. The user's own settings and key, else the
  system default user's (the household default, no grant needed). Set in
  Settings > Accounts & Integrations > Google Books / Open Library
  (`PATCH /api/users/me` with `google_books_key` and `book_metadata`); the
  cards' Test button is `POST /api/users/me/book-metadata/test`. The key is
  write-only: `GET /api/users/me` returns `book_metadata_status` without it.

Alongside the credentials, `/api/resolve` returns `credential_sources`
(`own` / `granted` / `shared` / `absent` per service) and
`shared_credential_owner`. A user's own credentials always win; a grant
(per service, admin-only, revocable, recorded) is the only way another user can
borrow the system default user's credentials. See
`docs/PER_USER_CREDENTIALS.md`.

## What It Is Meant To Do

- remain the source of truth for user identity and secret material
- hold DB-backed authorization flags such as `is_admin`
- own future workspace-role and provider-binding metadata instead of pushing
  user-specific access control into static JSON files
- eventually replace environment-seeded user state with explicit admin-managed
  records
