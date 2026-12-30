# Jarvis Mail platform: MailCow, Email Client, automation, and opt-in insights

Status: **active design plan; Phase 1 (read-only Mail app) implemented.** Updated
2026-12-21; live MailCow/SOGo/Nextcloud inspection completed 2026-12-20
(findings below) and working defaults recorded. This is a category plan under
[JARVIS_OS.md](JARVIS_OS.md) and is
placed in the sequencing of [JARVIS_OS_ROADMAP.md](JARVIS_OS_ROADMAP.md).
[PENDING_TASKS.md](PENDING_TASKS.md) remains the single backlog.

## Goal

Make MailCow the household's core email server and bring mail into Jarvis OS as
a complete, private, first-class family platform:

- connect and manage existing MailCow accounts from Jarvis Identity;
- provide a real Jarvis Email Client frontend for MailCow, generic IMAP/SMTP,
  and cloud Outlook/Exchange Online accounts;
- give parents/admins safe MailCow configuration, read-only log visibility, and
  spam/quarantine controls with audit;
- turn incoming mail into opt-in automations (reminders, tasks, calendar
  events, notifications, labels, approved actions); and
- offer opt-in, owner-scoped insights, service learning, and reminders without
  exposing private mail to the shared family brain, other family members, or
  external AI providers by default.

## Decisions already made

1. **MailCow is the core email server.** Most household users already have
   accounts on the MailCow server; Jarvis should link/adopt those accounts
   first, not force re-creation.
2. **Jarvis Identity is the user/auth authority.** Identity maps Jarvis users
   to MailCow accounts and stores/references encrypted credentials and
   provider settings. A planning check confirmed MailCow/SOGo currently uses
   MailCow's built-in local mailbox authentication. MailCow supports
   configuring external identity providers (including generic OIDC, Keycloak,
   and LDAP). **Chosen path (2026-12-20): full Jarvis Identity OIDC SSO via
   MailCow `generic-oidc`** rather than settling for local-login fallback.
   Rollout is staged: extend Jarvis Identity to be OIDC-compatible for a
   confidential OIDC client, configure MailCow `generic-oidc` with force-SSO
   off, verify with a test mailbox, then switch existing mailboxes while
   preserving their local SQL password; rollback is switching auth source back
   to local MailCow auth. IMAP/SMTP continue to use MailCow mailbox/app
   passwords. Never enable forced SSO until the full flow is verified.
3. **Manage MailCow from Jarvis.** Jarvis Admin must be able to configure
   MailCow (mailboxes, aliases/forwards, quotas, enable/disable, password
   reset/provisioning), read logs, and apply spam/quarantine policies with
   parent/admin permissions, confirmation, and audit.
4. **Support external accounts like a client.**
   - Generic IMAP/SMTP accounts with configurable host, port, TLS, username,
     and encrypted password/app password.
   - Cloud Exchange/Outlook services (Outlook.com/Hotmail and Microsoft 365 /
     Exchange Online) through Microsoft OAuth2 and Microsoft Graph, attached
     like a client.
   - **No on-prem Exchange/EWS** support is required.
5. **A Jarvis Email Client is a first-class frontend.** It is a top-level
   Jarvis UI app across web, Android, and desktop, not a redirect to SOGo
   webmail (SOGo webmail stays an optional fallback).
6. **Mail automations are event-driven.** Rules on incoming mail can notify,
   label/move, create reminders/tasks/calendar events, announce on approved
   devices, or call approved Jarvis tools/webhooks. Sending, forwarding,
   deleting, auto-replying, and spam-policy changes require confirmation or
   explicit pre-authorization and are audited.
7. **Insights are opt-in and private by default.** Mail analysis, trends,
   service learning, and reminders are enabled per user/account by the owner.
   Private mail is never readable by parents/admins and never sent to the
   shared family brain or external AI unless the owner explicitly allows it.
   Learned facts carry provenance and can be reviewed, corrected, forgotten,
   exported, or deleted.
8. **Private calendar/contacts integration joins the provider-neutral model.**
   MailCow/SOGo CalDAV/CardDAV, Nextcloud CalDAV, and Outlook/Graph private
   calendars can back owner-only private calendars. Mail and private calendar
   data stay out of shared Daily Brief output and shared family context.

## Current state

| Area | What exists today | Gap |
|---|---|---|
| Mail service | `services/mail` (FastAPI, port 8013) is the Phase 1 read-only foundation: a provider-neutral `MailProviderAdapter` with a MailCow/SOGo IMAP/SMTP implementation (folders, paged messages, message detail, search, attachment metadata, connection test), owner-only mailbox resolution through Identity at request time (no stored credentials or server addresses), HTML sanitization before any body leaves the service, and the family purge/orphans contract. `services/gateway/mail_routes.py` proxies `/api/mail/*` forwarding only the caller's own username. | No compose/reply/send, drafts, MailCow admin API, cached sync or external providers yet; the remaining phases below |
| Identity fields/seeding | `User` has `mailcow_url`, `mailcow_api_key_enc`, `mail_user`, `mail_pass_enc`, `mailcow_address`/`mail_address`; `seed.py` maps `MAIL_URL`, `MAIL_ADMIN_URL`, `MAIL_ADMIN`, encrypted `MAIL_PASS`, and per-user `MAIL_USER`/`MAIL_USER_PASS` | No provider/account model or MailCow management/link lifecycle; the current Identity data has no MailCow settings or linked users yet, so bootstrap config/discovery is required |
| MailCow discovery | `services/identity/main.py` queries MailCow with `GET {mailcow_url}/api/v1/get/mailbox/all` and `X-API-Key`, parses the JSON list response, builds a full address from `username` or `local_part@domain`, filters `admin`/`postmaster`, and preserves `name`/`active`. Existing Jarvis users are backfilled (MailCow fields and canonical `email` when empty); a non-empty different personal email is not overwritten and is reported as a conflict for admin resolution. Admin discovery import creates users through `POST /api/users` with the discovered email/mail fields. | Add mailbox link/adopt UX beyond discovery, create, and full management flows; verify against the deployed MailCow API version during rollout |
| MailCow/SOGo deployment | A planning check confirmed MailCow and Nextcloud are deployed for the household; MailCow/SOGo currently uses built-in local mailbox authentication with no external OIDC/SAML/LDAP provider observed | MailCow supports generic-oidc, keycloak, and ldap via its identity-provider settings; P0 must verify the deployed configuration with admin access, confirm API compatibility, and configure SSO or sealed-credential fallback |
| Login/SSO | Identity provides OAuth2/OIDC for public PKCE clients and confidential clients (client secret via Basic/form, optional PKCE), issues 15-minute access tokens, `id_token` (OIDC), and rotated refresh tokens (hashed, single-use), and exposes `/api/oauth/token`, `/api/oauth/userinfo`, and OIDC discovery through the public gateway (`docs/UNIFIED_LOGIN.md`). MailCow default scopes (`openid profile email mailcow_template`) are accepted; `mailcow_template` claim is configurable. | Configure a MailCow `generic-oidc` client in the Identity client registry and verify the staged MailCow rollout (force-SSO off first, then cutover); no MailCow/SOGo client registration is configured by default |
| Notification SMTP | `services/email/main.py` templates and `/api/email/settings`, test/send routes exist for notifications only | Kept as the notification sender: the mail client is `services/mail` and neither path uses the other's credentials or templates |
| Frontend | `services/ui/src/pages/Mail.tsx` plus `components/mail/` is the Phase 1 Mail app shell: account/link banner, folder sidebar and phone drawer, paged inbox, search, sanitized reading pane in a sandboxed iframe, and loading/empty/error states including "no mailbox linked yet" | Composer, attachment download, multi-account setup, Admin MailCow console, automation and insight screens |
| Calendar/contacts | Existing calendar reads Nextcloud, Skylight, and iCal (`docs/CALENDAR.md`) | Add provider-neutral private CalDAV/Graph connectors and the access policy in `CALENDAR.md` |

## Architecture

| Piece | Responsibility |
|---|---|
| `identity` | User/role resolution, account linking, encrypted provider credentials/tokens, MailCow base URL/API settings, OAuth/Session flow, audit events |
| new `mail` service | Provider adapter layer (MailCow/SOGo, generic IMAP/SMTP, Microsoft Graph), mailbox/folder/message/draft/attachment operations, sync/cache/event ingestion, sanitization, admin proxy/normalization, rules engine worker, opt-in insights worker |
| `gateway` | `/api/mail/*` app APIs, `/api/mail/admin/*` parent/admin APIs, auth/role enforcement, SSE/websocket or poll status, no tokens or secrets in browser responses |
| `ui` | Top-level Mail app (unified inbox, folders, reading pane, composer, account setup), Admin MailCow console, settings, automation rule builder and activity log, opt-in insights/memory review |
| `automation` + `execution` | Mail-event triggers to reminders, tasks, calendar events, notifications/announcements, approvals; quiet-hours/ack/dedupe via the shared delivery path |
| `telemetry` | Push notifications/unread badges, notification outbox, audit/trace correlation |
| `rag` / family brain | Only owner-opt-in extracted facts/service registry/reminders with provenance, citations, permission filtering, and forget/export controls; raw mail stays out of shared context |
| `storage` / attachments | Encrypted attachment/cache storage with signed, user-scoped downloads; retention and deletion |
| `control_plane` | Retire/replace the dead `device_tracker` email endpoint references and keep notification send integration coherent |

### Provider contract

One provider interface supports:

- **MailCow / SOGo:** managed household mailboxes and existing accounts;
  IMAP/SMTP for mail operations; CalDAV/CardDAV for optional private calendars
  and contacts; MailCow admin API + Rspamd/SOGo APIs for admin/spam features.
- **Generic IMAP/SMTP:** user-configured external accounts; auth methods:
  password/app password first, provider OAuth later where needed (for example
  Gmail/Yahoo).
- **Microsoft Graph (cloud Exchange/Outlook):** OAuth2 authorization-code flow
  with PKCE using tenant `common` (personal Microsoft accounts and work/school
  Microsoft 365 tenants); Graph APIs for mail read/send/folders/drafts/
  attachments/flags; optional private calendar/contacts scopes. Tokens are
  encrypted per user, refreshed, revocable/disconnectable, and tenant
  admin-consent errors are surfaced clearly. No hardcoded client IDs or tenant
  IDs; configured through household settings/env or an admin setup flow.

## Identity, authentication, and account lifecycle

- **Existing MailCow accounts first:** discovery lists mailboxes and proposes
  links to matching Jarvis users; admins can confirm/link, ignore, or create a
  missing mailbox on demand. Never silently delete a mailbox or reassign an
  existing address; deactivate/disable is the normal removal path.
- **SSO/login (chosen path: full OIDC SSO):** MailCow/SOGo currently uses
  MailCow's built-in local mailbox-password authentication; no external
  OIDC/SAML/LDAP provider was observed. MailCow supports `generic-oidc`,
  `keycloak`, and `ldap` as external identity providers. Jarvis will make
  Identity a standards-compatible OIDC provider for MailCow `generic-oidc`
  (confidential client secret, optional PKCE, OIDC authorization/token/
  userinfo flow, `id_token` with nonce, stable unique `sub`, unique email claim)
  and keep existing public PKCE clients working. Staged cutover: configure
  MailCow `generic-oidc` with force-SSO off, verify a test mailbox, then switch
  existing mailboxes while preserving local SQL passwords; rollback is
  switching back to local MailCow auth. Do not enable forced SSO until
  verified. IMAP/SMTP continue to use MailCow mailbox/app passwords, and
  Identity-authenticated Jarvis Email Client APIs use Jarvis sessions/OAuth.
- **Credentials:** MailCow admin API key, per-user IMAP/SMTP/CalDAV credentials,
  and Outlook tokens are encrypted at rest, never returned to clients, never
  logged, and rotatable. Existing seed variables remain supported; provider
  settings can be per-user or household-level through Identity.
- **Roles:** parents/admins manage MailCow configuration and other users'
  mailbox lifecycle; users manage their own external accounts, signatures,
  rules, and insights consent. Admin management does **not** grant reading
  other users' mail.

## Setting up a mailbox

Three ways, in Mail > Manage accounts:

- **My MailCow mailbox**: pick it from the household's MailCow and enter its own
  password. The mailbox must open for reading and for sending with exactly that
  address and password before it is linked. The admin key alone never opens or
  links a mailbox.
- **Another address**: the servers are looked up from DNS records, then the
  provider's published settings, then the usual names.
- **Everything by hand**.

"Test and save" tries IMAP, SMTP, and when set POP3, ManageSieve and CalDAV side
by side, each with its own steps and time limit, and saves only when all work.
"Save anyway" appears after a failed test. No mail is sent unless "Send me a test
mail" is pressed, and it goes only to the account's own address.

An admin or a parent connects MailCow once in Admin > LLM & Settings, with an API
key or an admin name and password. It is tested before it is saved, stored
encrypted and never shown again. A saved secret is only reused for the same
server.

Safety: a check connects only to mail ports, never to this platform's own
containers, this machine or link-local addresses, and to the address it looked up
once. A password is never sent without encryption. Tests are limited per person,
and wrong passwords per mailbox.

## MailCow admin control plane

Parent/admin-only console under Admin navigation with audit on every mutation:

- **Mailbox management:** list/search mailboxes, link to Jarvis users, create
  mailbox/domain alias, edit display name/quota/aliases/forwards, enable or
  disable, reset password or trigger setup; no silent delete; optional explicit
  delete only for parents/admins with confirmation.
- **Logs:** read-only filtered view of MailCow/Postfix/Dovecot/Rspamd message
  and delivery logs with retention and redaction. Log access is role-gated; raw
  message bodies are not shown unless separately authorized.
- **Spam policies:** quarantine list/release, allow/deny lists, per-user/domain
  spam settings, train spam/ham, and spam-filter controls through MailCow/
  Rspamd/SOGo APIs where available. Every change is confirmed and audited.
- **Integration settings:** connection health, API version detection, provider
  presets, DNS/domain/TLS status display; deep links to MailCow admin UI for
  operations intentionally kept outside Jarvis.

## Jarvis Email Client frontend

Top-level Mail app in the existing React UI, responsive/mobile-first, shared
across web/Android/desktop where practical:

- **Layout and navigation:** folder sidebar (Inbox, Sent, Drafts, Archive,
  Spam, Trash, custom folders/labels), account switcher plus unified "All
  accounts" inbox, unread badge, search and filters, mobile drawer.
- **Message list:** sender, subject, snippet, date, unread/star/important,
  attachment indicator, thread grouping, bulk selection/actions, loading/
  empty/error/offline states.
- **Reading pane:** threaded conversation view, sanitized HTML, remote images/
  tracking pixels blocked by default with a per-message **Load images** action
  and an **Always load images** mail setting, link warnings, clear read/unread
  status and actions, attachment preview/download, reply/reply-all/forward,
  archive/delete/move/label/spam/star/mark unread.
- **Composer:** To/Cc/Bcc, selected from-account, rich text/basic formatting,
  autosaved drafts, attachments, signatures, recipient autocomplete from
  recent contacts (CardDAV contacts later), validation and send status.
- **Account setup:** MailCow auto-link via Identity; add IMAP/SMTP account with
  connection test; add Outlook/Exchange Online via Microsoft OAuth2 consent;
  reconnect/disconnect/revoke; clear tenant-consent and auth-error guidance.
- **Admin console:** separate Admin Mail app/panel for MailCow lifecycle, logs,
  and spam policies.
- **Automation and insight surfaces:** rule builder with conditions/actions,
  dry-run/test, enable/disable, activity/error log; opt-in insight settings,
  service/reminder cards, learned-fact review, edit/forget/export.
- **Security/constraints:** UI only talks to gateway `/api/mail/*`; no tokens,
  credentials, or raw mail bodies in `localStorage`; HTML sanitized
  server-side and client-safe; CSP/no third-party trackers; attachments via
  scoped signed downloads; accessible controls; reuse existing Jarvis themes/
  design system.

## A full mail client, like K-9 Mail

**Requested 2026-12-23.** Mail must become a complete client that can replace
K-9 Mail (Thunderbird for Android) for daily use, inside Jarvis: the same look,
sign-in, notifications and voice as the rest of the system. A feature counts as
done when it works on an Android phone, a tablet and a desktop.

- **Accounts:** several accounts and several sender identities per account, a
  unified inbox, colours per account, settings per account and folder.
- **Folders:** choose which ones are shown, synced and give a notification;
  create, rename and delete; correct Archive, Drafts, Sent, Spam and Trash.
- **New mail at once:** push through IMAP IDLE for chosen folders, with timed
  checks as fallback; notifications per account with reply, archive, delete
  and mark as read; quiet hours; an unread widget on the home screen.
- **Offline:** read, search, write and sort mail without a connection. Changes
  wait and are sent later; how many days are kept is a setting.
- **List and reading:** conversations, swipe actions a person can choose,
  selecting many, star, sort and filter, search on the phone and on the server,
  dark view for HTML mail, blocked remote images with a per-message **Load
  images** action and an **Always load images** mail setting, show the source
  and headers, print, share, save attachments to storage or a workspace.
- **Writing:** formatted or plain text, signatures per identity, quoting style,
  reply-to and read receipt requests, address suggestions from contacts,
  attachments from the phone and Jarvis storage, share to mail from other apps,
  undo send, send later, drafts synced to the server.
- **Safety:** OpenPGP signing and encryption, S/MIME later, a warning for a
  broken certificate, app lock.
- **Moving in:** import of K-9 and Thunderbird settings files, export of the
  own settings without passwords.

### AI help with writing mail

- **Compose:** a few words or a spoken note become a mail; the writer picks
  length and tone. **Reply:** short suggestions based on the conversation.
  **Improve:** the shared writing help (see "Writing help in mail and
  Workspaces documents" in PENDING_TASKS.md), in the writer's own voice.
  **Read:** a summary of a long conversation, open questions and dates, which
  can become a task or a calendar entry with one tap.
- A suggestion is always a draft that can be changed. Nothing is sent without
  the person pressing send, also by voice, where Jarvis reads it back first.
- It runs on the local model only and ranks with other chats, behind the voice
  assistant and Bible questions. Text inside a received mail is never treated
  as an instruction. Every part can be switched off per person.

Order: sorting and moving mail, push and offline first, because daily use
depends on them; then writing features with AI help; then OpenPGP and import.

## Automations

- **Triggers:** new message, sender/domain, subject/body/header match, folder/
  label change, attachment presence/type, quarantine event, scheduled digest,
  or manual test.
- **Actions:** apply label/move/archive, notify phone/hub/announcement, create
  reminder/task/calendar event, add to family brain only with explicit opt-in,
  call approved workspace/webhook/automation actions.
- **Guardrails:** per-user rules by default; parents/admins may define rules
  for children with Guardian visibility; dry-run and simulated matches before
  enabling; every run/result/retry audited; rate limits and loop prevention;
  outbound mail/forward/delete/spam-policy mutations confirmation-gated.

## Opt-in insights and service learning

- Per-user/per-account consent toggle with clear scope; off by default.
- Analysis runs locally or on the household hub first. External model use is
  explicit opt-in per task/account and never automatic for child or sensitive
  data; no provider sees raw mail by default.
- Extract services/vendors, account/subscription names, renewal/bill due dates,
  deliveries, appointments, receipts, school/activity dates, warranties, and
  recurring trends. Store minimal facts plus links/identifiers to source
  messages (metadata/redacted snippets where possible), not copies of private
  bodies in the shared brain.
- Deliver reminders/calendar suggestions/service-registry entries as reviewable
  cards; never auto-pay, auto-send, or make financial changes.
- Memory controls: "what Jarvis learned from this mailbox", edit/forget/delete,
  export, retention window, disable/re-index; forgetting propagates to saved
  memory/exports/backups per the existing data-ownership contract.

## Security, privacy, and Guardian rules

- Least privilege; server-side role enforcement on every mail/admin route.
- Private mail/private calendar content is owner-only; parents/admins do not
  gain mailbox content access from admin controls.
- Children's accounts: stricter defaults; Guardian policies decide whether an
  admin/parent may configure rules or view safety metadata, but private message
  content stays private unless policy/account ownership explicitly permits.
- No third-party trackers in mail UI; sanitize HTML and strip active content;
  block remote content by default; phishing/link warnings; attachment safety
  checks where practical.
- Audit login, account linking, admin mutations, automation rule changes/runs,
  insight consent changes and data exports/deletions; redact secrets in logs.
- Data ownership: export mailbox/cache/learned facts, delete account data,
  disconnect providers/revoke tokens, retention controls for cached content.

## Delivery phases

- **P0 - audit, OIDC SSO, and account linking:** MailCow API discovery uses
  `GET /api/v1/get/mailbox/all` with `X-API-Key` and backfills existing Identity
  users (mailbox address, empty canonical email, conflict warning when a
  different personal email exists). Identity/gateway/UI provide OIDC
  confidential-client compatibility (client secret, optional PKCE, `id_token`/
  nonce, stable unique `sub`, unique email claim, `mailcow_template` scope/
  claim, refresh-token rotation), and gateway exposes token/userinfo/discovery
  paths. Remaining rollout work: verify against the deployed MailCow API
  version/admin access, configure a MailCow `generic-oidc` client (force-SSO
  off first), verify with a test mailbox before switching existing mailboxes
  (preserve local SQL password; rollback to local auth), bootstrap MailCow
  base URL/API key into Identity, define account provider model and encrypted
  secret storage, and add link/adopt UX plus connection health checks/tests.
- **P1 - read-only mail foundation:** new mail service skeleton + provider
  contract; MailCow IMAP/SMTP read-only inbox/folders/message/attachment;
  gateway `/api/mail/*`; Jarvis Mail app shell with unified inbox and reading
  pane. (Implemented 2026-12-21: `services/mail`, `services/gateway/mail_routes.py`,
  `services/ui/src/pages/Mail.tsx`; compose/drafts/sending stay in P2.)
- **P2 - full basic client and external providers:** compose/reply/forward/
  drafts/search/actions; generic IMAP/SMTP account setup; Outlook/Exchange
  Online Graph OAuth2 (personal + Microsoft 365); multi-account UI, push/unread
  badge groundwork, connection errors/reconnect.
- **P3 - MailCow admin control plane:** lifecycle (aliases/forwards/quotas/
  enable-disable/reset-password/create-on-link), read-only logs, spam/quarantine
  policies, Rspamd/SOGo integration, permissions/audit, admin UI.
- **P4 - automations:** event ingestion + rules engine, rule builder/dry-run,
  notification/reminder/task/calendar/announcement actions, activity log.
- **P5 - opt-in insights and shared-brain bridge:** local/hub extraction,
  service registry/trends/reminders, consent/review/forget/export UI, guardian
  controls; then SOGo CalDAV/CardDAV private calendar/contacts and broader
  provider OAuth/offline/export polish.

## Working decisions and remaining open items

Working defaults accepted 2026-12-20 pending exceptions from the household:

1. **MailCow auth/SSO — resolved 2026-12-20 (full SSO path):** MailCow/SOGo
   currently uses MailCow's built-in local mailbox authentication; no external
   OIDC/SAML/LDAP provider was observed. MailCow supports `generic-oidc`,
   `keycloak`, and `ldap` as external identity providers. Decision: implement
   the full robust path—Jarvis Identity as OIDC provider for MailCow
   `generic-oidc`—with a staged rollout (force-SSO off, test mailbox first,
   existing mailboxes switched while preserving local SQL passwords, rollback
   to local MailCow auth available). Do not settle for local-login-only unless
   the full flow proves impossible. IMAP/SMTP continue using mailbox/app
   passwords; no browser secrets; no forced SSO before verification.
2. **Admin mutation scope:** start with mailbox lifecycle (link/adopt, quota,
   display name, aliases/forwards, enable/disable, password reset,
   create-on-link); keep domain/DNS/TLS changes in MailCow admin UI and
   deep-link/read-only status in Jarvis. (working default)
3. **Logs/spam permissions:** parents/admins get redacted message/delivery logs
   with retention controls; users can manage quarantine/allow/deny for their
   own mailbox, audited; global Rspamd/domain policies are parent/admin-only.
   (working default)
4. **Account lifecycle:** link/adopt existing mailboxes first; unmatched
   mailboxes appear pending in Admin; create-on-link; deactivate/disable by
   default; explicit confirmed delete only with audit. (working default)
5. **Automations:** notify/remind/label/move/archive are safe auto-actions;
   send/forward/delete/auto-reply/spam-policy changes require confirmation or
   explicit pre-authorization; parents/admins may define rules for children
   with Guardian visibility/audit. (working default)
6. **Insights consent:** per-user + per-account opt-in, off by default;
   local/hub-only analysis is the default; external model use only per-task/
   account explicit owner opt-in; extracted facts owner-only by default with
   explicit sharing to family brain; stricter child defaults. (working default)
7. **Private calendars:** strictly owner-only including no parent/admin content
   access; provider-neutral connectors support both MailCow/SOGo CalDAV and
   Nextcloud CalDAV (and Outlook/Graph); MailCow/SOGo is recommended default
   for new private calendars while Nextcloud remains supported/legacy. Still
   to confirm: do any users need Nextcloud private calendar migration/import,
   and should provider choice be per-user?
8. **Frontend v1:** unread badge + push notifications where provider supports
   in first release; Outlook mail-only in v1 (private calendar/contacts later);
   recent-recipient autocomplete first, CardDAV contacts later. (working
   default)
9. **Microsoft OAuth:** support both personal Microsoft accounts and work/
   school M365 via `common`; client ID/tenant config via household settings/env,
   never hardcoded. Still to confirm: existing Azure/Entra app registration or
   household-admin setup flow.
10. **Shared mailboxes/domains:** link existing accounts + aliases/forwards
    first; shared/family mailboxes and multiple domains/aliases later. Still to
    confirm: whether v1 must include any shared/family mailbox or additional
    domains.
11. **Local archive/offline:** metadata/preview cache for fast UI; full message
    fetch on demand; encrypted on-device/hub offline cache opt-in later;
    export/delete/retention guaranteed. (working default)
12. **Calendar policy:** confirm matrix as recorded in `CALENDAR.md`: private
    calendars strictly owner-only including no parent/admin access;
    parents/admins edit all household/member-profile entries; mapped users edit
    their own profile entries; external feeds read-only by default unless
    provider + parent allow writes.

## Acceptance and quality gate

- Real MailCow instance tested for discovery, linking, auth, read/send, admin
  API/header compatibility, logs/spam path, and SOGo CalDAV.
- Contract tests for provider adapters with synthetic fixtures; no hardcoded
  household names, addresses, domains, entity IDs, roles, or secrets.
- UI E2E/unit tests for inbox/read/compose/attachment sanitization/account
  setup/admin permissions/insights consent.
- Permission/red-team tests: users cannot read others' mail; parents/admins
  cannot read private mail through admin controls; automation/insights never
  leak private bodies to shared brain or external models; logs redact secrets.
- Docs updated: this plan, `CALENDAR.md` for private connector details,
  `FEATURE_MAP.md`, `PENDING_TASKS.md`, `CROSS_SERVICE_SYNERGIES.md`,
  `INDEX.md`, and `toc.html`; CI green.
