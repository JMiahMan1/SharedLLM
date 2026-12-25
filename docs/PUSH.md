# Push Notifications (ntfy, no Google)

All phone notifications travel over one self-hosted push server, ntfy, running
in the Jarvis stack. Nothing goes through Google. The Jarvis Android app holds
the only connection, and it is also a UnifiedPush distributor, so other apps
on the phone (Nextcloud Talk, DAVx5, Matrix and Mastodon clients) can use the
same connection.

This document is the contract the services and the app are built against.

## Pieces

| Piece | Where | Job |
|---|---|---|
| `ntfy` container | `docker-compose.yml`, config `ntfy/server.yml` | Stores and fans out messages. Internal only, except UnifiedPush endpoints. |
| Telemetry | `services/telemetry` | The only publisher of Jarvis notices. `POST /api/telemetry/notify` checks the person's preferences, writes the in-app outbox, sends browser web push, then publishes to ntfy. |
| Gateway | `services/gateway` | Authenticates phones and proxies their subscription stream to ntfy; hosts action callbacks and UnifiedPush registration. |
| Identity | `services/identity` | Stores each person's notification preferences and their UnifiedPush registrations. |
| Android app | `services/ui/android` | One background service reads the stream, shows notifications, and acts as a UnifiedPush distributor. |

## ntfy

- Image `binwiederhier/ntfy:v2.28.0` (upstream, nothing to build), `serve`
  with `ntfy/server.yml`; users, tokens, ACL and message cache live in the
  `ntfy_data` volume. No web app, no sign-up, no login.
- `auth-default-access: deny-all`. One ntfy user, `jarvis`, with read-write on
  every topic. ntfy provisions the user and its access token on every start
  from `NTFY_AUTH_USERS` and `NTFY_AUTH_TOKENS` in `.env` (never in the repo;
  `.env.example` says how to generate them). The same token is `NTFY_TOKEN`,
  which telemetry and the gateway use; phones never see it.
- `everyone` gets write-only on `up*` topics, so outside servers can deliver
  to UnifiedPush endpoints. Nobody but `jarvis` can read any topic.
- Message cache 12h, attachments off, `behind-proxy: true`, keepalive every
  30s. Limits are below.
- No Caddy route to ntfy except: `POST /push/up*` on the public site goes to
  ntfy with the `/push` prefix stripped and `up=1` added (so a binary,
  encrypted body is kept as the message, base64-encoded, whatever headers the
  sender used). A body over 4096 bytes gets 413 from Caddy. Other methods
  there get 405.
- `scripts/deploy_remote.sh` runs `docker compose up -d ntfy` on every deploy,
  which starts it when it is not running. A change to `ntfy/server.yml` needs
  `docker compose restart ntfy`; a Caddyfile change needs Caddy restarted.

### Limits

Anyone on the internet can POST to an `up*` topic, so what they can store is
bounded:

- Each outside address may publish 2000 messages a day
  (`visitor-message-daily-limit`), each at most 4096 bytes
  (`message-size-limit`, and Caddy's `request_body max_size 4096` before
  that; 4096 is the UnifiedPush minimum a distributor must accept), within
  ntfy's default request limit (a burst of 60, then one per 5 s). Messages
  are kept 12h (`cache-duration`). ntfy has no setting for the total size of
  its message cache; these limits are the bound instead: one address can keep
  at most 2000 messages of 5464 bytes (a 4096 byte binary body, base64) in
  the cache, about 11 MB.
- Subscriber-based limiting (`visitor-subscriber-rate-limiting`) stays off:
  it would charge outside senders to the subscriber, the gateway, which is
  exempt.

How ntfy knows the sender's address. Public traffic reaches Caddy's `:80`
site (host port 8080) from one reverse proxy on another machine; nothing else
on the server (its nginx serves only another site) is in that path. Caddy
replaces `X-Forwarded-For` with its immediate peer unless that peer is
trusted, so without trust every outside sender looked like the proxy itself.
`PUBLIC_PROXY_IP` in `.env` names that proxy: Caddy's `:80` server trusts it
alone (`trusted_proxies static`) and appends it to the client address it
forwarded, and ntfy removes it again (`proxy-trusted-hosts`, set from the
same variable in `docker-compose.yml`) and takes the address before it. Any
other peer still has `X-Forwarded-For` replaced by its own address, so
nobody can claim another address, including a stack address.

Exemptions. The `jarvis` user has no ntfy tier, and ntfy limits a user
without a tier by address like any visitor (only a tier makes limits per
user). The gateway (one subscription per phone stream) and telemetry (every
notice) would hit the request and daily message limits, so their fixed
addresses, 172.27.0.252 and 172.27.0.253 (`ipv4_address` in
`docker-compose.yml`), and only those, are exempt
(`visitor-request-limit-exempt-hosts`); an exempt address skips both limits.
The subscription limit has no exemption in ntfy and is raised to 200 for the
gateway's streams. Nothing else on the stack network is exempt.

Found on the live server (2026-10-15): Caddy's access log shows every request
for the public host name arriving from 192.0.2.30 (a Caddy, `Via: 1.1
Caddy`) with `X-Forwarded-For` and `X-Real-Ip` of 192.0.2.1, the router,
for every client, GitHub's webhook deliveries included. So that proxy itself
sees all of the internet as the router's address: until the router forwards
without rewriting the source address, all outside senders share one limit
(2000 a day, one 60 request burst). This still keeps outside traffic apart
from the stack and from the LAN, but per-sender limits need the router fixed.

### Topics

- `jarvis-<user>-<secret>`: a person's Jarvis notices. `<secret>` is 24 random
  URL-safe characters, created once per person and kept in identity
  (`user.push_topic`). Every device of that person reads this topic.
- `up<32 random chars>`: one per UnifiedPush registration (one app on one
  device). Unguessable; it is the capability.

## Publishing a Jarvis notice

Every service keeps calling telemetry; nobody else talks to ntfy.

`POST /api/telemetry/notify` (internal secret), body:

```json
{
  "user": "<member>",
  "category": "chat",
  "kind": "chat",
  "title": "Alex",
  "body": "On my way",
  "priority": 4,
  "tag": "chat:abc123",
  "data": {"link": {"route": "chat", "path": "/family", "query": {"chat": "abc123"}, "hash": "",
                    "focus": "msg-42", "guard": "member", "href": "/family?chat=abc123&focus=msg-42"}},
  "actions": [
    {"label": "Reply", "type": "reply", "callback": "chat_reply", "params": {"token": "abc123"}},
    {"label": "Open", "type": "view", "url": "/family?chat=abc123&focus=msg-42"}
  ],
  "once": "chat:abc123:42"
}
```

- `data.link` (required) is where a tap goes: see "Deep links" below.
  Telemetry sets `data.url` to the link's `href` for older apps.
- `category` (required for new senders, defaults to `general`) is what
  preferences switch on and off. Categories:
  `chat`, `call`, `family_presence`, `family_safety`, `guardian_apps`,
  `leave_by`, `calendar`, `timers`, `bible`, `games`, `reports`, `home`, `jobs`,
  `raven`, `app_updates`, `health`, `weather`, `weather_warning`, `garden`,
  `memories`, `admin` (admins only). Official warnings use `weather_warning`, so they can
  have their own high-importance Android channel.
- `priority` 1 to 5 (ntfy's scale; 5 = urgent, used for SOS and leaks).
- `audience` is `"all"` (everyone, the default) or `"parents"`: a parents-only
  notice is never delivered to a minor (`child` or `teen`, identity's
  `MINOR_FAMILY_ROLES`). Telemetry resolves the household roles from identity's
  user list (cached 60s) and drops the notice for a minor
  (`"dropped": "audience"`); if identity cannot be read the notice is refused
  (503), never delivered blind. Updates, system and ops notices use it.
- `tag` groups and replaces: a newer notice with the same tag replaces the
  older one on the phone (timer countdowns, "N new messages"). The phone
  re-reads its screen-time status at once on any `family_safety` notice tagged
  `screen-time:` (a bonus, a granted request, an approved chore
  `screen-time:chores-approved:<child>`, a pause).
- `signal: true` makes it data-only: telemetry publishes it to the person's
  ntfy topic and nothing else (no notification list, no web push, no replay).
  The phone acts on its `kind` and shows nothing; the kinds are
  `screen_time_refresh` (a parent changed a child's rules: re-read the status
  now) and `timer_sync` (a timer or alarm was added, changed, paused or
  cancelled: the device keeps its own compact copy under `data.timer` and can
  ring it even when the server cannot be reached - see "Android" below; sent
  by `services/execution/handlers/timer.py` on every timer change, tagged
  `timer-sync:<id>`, priority 2). An app too old to know the kind shows it as
  an ordinary quiet notice, so a signal still carries a readable title and
  body.
- `actions` (up to 3):
  - `view`: opens `url`: an in-app path (`/wander?person=leo`) opens in the
    app, an `https://` URL with a host (SOS Directions) opens in the
    browser. Any other URL is dropped by the phone. The notice's own
    `data.url` (a tap on it) stays in-app only.
  - `callback`: the phone calls `POST /api/push/action` on the gateway with
    `{"callback": ..., "params": ..., "reply"?: text}` and the person's own
    API key. Allowed callbacks are a fixed list in the gateway
    (`PUSH_CALLBACKS`); unknown names are rejected.
  - `reply`: a callback that first asks for text inline in the notification.
- Telemetry drops a notice whose category the person turned off (except
  `family_safety` priority 5 SOS, which cannot be turned off), and records it
  nowhere.
- ntfy message: topic = the person's topic, `message` = JSON of the notice
  above plus `id` and `created_at`, so the phone has everything in one field.
  ntfy's `title`, `priority` and `tags` (`[category]`) are set too. A notice
  whose JSON is over 4096 bytes is not published (ntfy would make it an
  attachment).
- `priority` defaults to 3; `label` is 1 to 40 characters; a `view` needs
  `url`; `callback`/`reply` need a lowercase `callback` name and an object
  `params`; `audience` must be `all` or `parents`. Anything else is a 422.
- `"user": "@admins"` sends the notice to every admin (identity's
  `GET /api/internal/push/admins`, cached 60s), each with their own
  preference check and `once` key; the answer is
  `{"status": "SUCCESS", "recipients": {user: result}}`, or 503 when identity
  cannot say who the admins are.
- Order per person: preference check (identity's
  `GET /api/internal/push/preferences`, cached 60s; unreadable counts as on),
  `once` dedupe (3 days; the key is released again if the outbox write fails,
  so the sender's retry is not taken for a duplicate), in-app outbox, browser
  web push, ntfy (the person's topic from identity's
  `GET /api/internal/push/topic`, cached 10 min). The outbox entry and the
  ntfy message carry the same `id`. Answer for
  one person: `{"status": "SUCCESS", "push": {...}, "ntfy": bool}`, or
  `{"status": "SUCCESS", "dropped": "preference"}`, or
  `{"status": "SUCCESS", "duplicate": true}`. A failing ntfy never fails the
  request: it is logged once until a publish works again, and the outbox
  still has the notice. Code: `services/telemetry/notices.py`,
  `services/telemetry/ntfy.py`.
- Browser web push carries the notice's `actions` and `tag`. The service
  worker (`services/ui/public/push-sw.js`) shows the buttons the browser can
  (Chrome shows two; the rest are in the bell). A `view` button opens its
  `url`; `callback` and `reply` (typed in the notice where the browser can ask
  for text) post `{callback, params, reply?}` to `POST /api/push/action`,
  the same call the bell makes. The page hands the worker the signed-in
  person's key (`lib/push.ts` `sharePushKey`) and takes it back on sign-out;
  with no key, or a key the gateway refuses, the worker says so in a notice.

## Deep links

Tapping a notice opens the page it is about, at the item: the exact message
in its chat, the mission in Raven Ops, the child's unlock request, the plant,
the found device. Every notice says where, as `data.link`, built by one helper:
`services/common/notice_links.py` (`link()`, also `notify.link`).

```python
notify.notice(parent, "family_safety", title, body,
              link=notify.link("member", username=child, focus=f"unlock-{request_id}"))
# {"route": "member", "path": "/family/member/sam", "query": {}, "hash": "",
#  "focus": "unlock-21", "guard": "parent", "href": "/family/member/sam?focus=unlock-21"}
```

- `route` names one of `ROUTES`, the pages a notice may open. `path` is that
  page (placeholders filled), `query` only parameters the page reads, `hash`
  only an anchor it knows (Devices' tabs, a Bible verse such as `v16`).
- `focus` is `<kind>-<id>`, one item on the page. The page marks the item with
  `data-focus-id="<focus>"`; the web app (`components/layout/DeepLinkFocus.tsx`)
  scrolls it into view and highlights it, then drops `focus` from the address.
  When the page never draws it within 12 s (answered, deleted, not this
  person's to see) the page stays as it is and a toast says "That unlock
  request is no longer here". The wait pauses while a gate is on screen
  (`data-deep-link-wait`, the private chat's lock). A route lists the focus
  kinds it can show; a kind only belongs there once the page marks it.
- `guard` is who the page is for (`member`, `parent`, `admin`, `beloved`,
  `private_chat`, `hub`). It is informational: every client sends the address
  through the app's router, so the page's own guard decides, exactly as for any
  other navigation. An admin page opened by someone else shows "You can't open
  this here" (`AccessRefused`), never a silent jump to the dashboard; a private
  chat or Beloved (see [BELOVED.md](BELOVED.md)) stays behind its own checks and lock.
- `href` is all of it as one in-app address; it is also `data.url`.
- `link()` refuses (`LinkError`) an unknown route, a parameter or anchor the
  page does not read, a value outside a page's fixed set (an admin tab), or a
  focus kind the page cannot show. `notify.notice()` refuses a notice without a
  link, and telemetry answers 422 to one without `data.link` or a `data.url` no
  page reads (`link_from_href` reads an older address into a link). A view
  button is an in-app page checked the same way, or an `https://` page.
- The clients read the routes from `services/ui/src/lib/noticeRoutes.json`,
  written by `python -m services.common.notice_links`; a test fails when it is
  stale. `tests/unit/test_notice_links.py` also fails when a `notice(...)` call
  in any service has no target, or names a route, parameter or focus kind that
  does not exist.
- Clients: the bell and toasts (`lib/noticeLink.ts` `noticeHref`), browser
  notifications (`push-sw.js` opens `data.link.href`), Android
  (`DeepLink.java`: the link becomes the notification's open intent, extra and
  `jarvis://open/...` data URI; `MainActivity` reads either on a running app, a
  cold start or after unlocking, and the web app's `open` listener navigates).
  The Windows Guard tray shows only its own local notices: a click on the time
  warning opens the time panel.

Targets, by sender (the item in brackets is the focus):

| Notice | Opens |
|---|---|
| chat, Jarvis answer | the conversation `[msg-<id>]` |
| private chat message, reminder | the private chat behind its lock (`private=1`) `[msg-<id>]` |
| private chat nudge, reaction, restore, password | the private chat (`private=1`) |
| Beloved notifications | see [BELOVED.md](BELOVED.md) |
| family call | Family > Calls (answering opens the call) |
| on my way, SOS, crash, check-in, battery, arrivals, long stop | the map at the person |
| watch battery | Devices > Family |
| unlock request | the child's page `[unlock-<id>]`; answered: the child's page |
| app, permission or site request | the child's page `[guard-<id>]` |
| more screen time | the child's page `[time-<id>]` |
| chore done? | the child's Time section `[chore-<check id>]` |
| concern, video call concern | the child's page `[concern-<id>]` |
| flagged app | the child's Apps & web `[app-<package>]` |
| blocked site, many flagged apps | the child's Apps & web |
| weekly recap | the guardian hub on that week `[recap-<week>]` |
| tamper | the child's Devices section |
| talk request, hard days | the child's page |
| a child's own answers (time, requests, pause, bonus, chores), cheers | Health > Today |
| step goal, weekly steps | Health > Fitness |
| fasting | Health > Today; prayer and shared fasts open the passage in the Bible |
| calendar reminder, leave by | the calendar on the event's day (day view) |
| timer, alarm | what it was made from (a note), else Family > Announce |
| place reminder | its note, else Notes |
| home alert | Cameras (doorbell, motion), else the device's history |
| HA automation (companion app) | its Jarvis page when it named one, else the entity's history, else the dashboard |
| weather, weather warning | `/weather?day=today`, or `/weather?alert=<id>` for one official warning |
| garden digest, weather alert | the plant (one), else the garden `[plant-<id>]` |
| valve, auto-water | the garden |
| song, picture | Family > Create |
| audiobook | its workspace |
| mission finished | its workspace, else Lab > Missions |
| mission needs approval | Raven Ops with the mission open (`?mission=`) |
| report ready / failed | Settings `[report-<id>]` / `[section-reports]` |
| app update (MDM, reminder) | Settings `[section-device]` |
| shared folder | Devices > Family |
| voice recordings to approve | Accounts & integrations `[voice-pending]` |
| new or moved device (admins) | Devices > Add `[discovery-<id>]` |
| device followed, keeps restarting (admins) | Devices > Setup `[entry-<entry id>]` |
| service, desktop, errors, HA down, deploy (admins) | Admin > System services |
| TLS, network, Cast watcher (admins) | Admin > Network |
| disk (admins) | Admin > Storage |
| expired credential (admins) | Admin > LLM & Settings |
| trainer (admins) | Lab > Training |
| find my phone | the app (the alarm has Stop) |
| Bible reminders | the reader at the passage (`ref`, `verse`, `#v<n>`) |
| game encouragement, score notices, game invite | Family > Games (`?tab=games&play=<slug>[&room=<code>]`) |

`scripts/notify_admins.sh` takes the page as its fifth argument (default
`/admin/services`). A deploy passes its entry on the What's new page
(`/changelog?focus=deploy-<id>`, written by `scripts/changelog.py`).

## Phones: the stream

`GET /api/push/stream` on the gateway, authenticated with the person's API key
(`X-Api-Key` or bearer). The gateway resolves the person, then streams ntfy's
JSON stream for their topic plus every `up*` topic registered to the calling
device (`X-Device-Id` header), using `NTFY_TOKEN`. Query `since=<ntfy id>` to
catch up after a reconnect (a message id, unix time, duration, `all`). The
response is ntfy's line-delimited JSON (`event: open | keepalive | message`,
`application/x-ndjson`), passed through unchanged: each message keeps its
`topic` (the phone routes `up*` messages by it) and ntfy's
`"encoding": "base64"` for binary UnifiedPush bodies. The client only ever
sees its own topic and its own device's `up*` topics.

- The topic list is fixed when the stream opens: reconnect after a register
  or unregister.
- ntfy's keepalive (every 30s) is the heartbeat. 75s without a line from ntfy
  ends the stream, as does ntfy closing it; the phone reconnects with
  `since`. A phone disconnecting closes the upstream connection.
- 401 without a real key, 400 without `X-Device-Id`, 503 when the server has
  no `NTFY_TOKEN`, 502 when ntfy is unreachable or refuses.
- Successful streams are routine polls (`_ROUTINE_POLL_PREFIXES`): not sent to
  the logging service.
- Code: `services/gateway/push_routes.py`.
- `GET /api/push/up` (below) is how a phone checks its own UnifiedPush
  registrations each time this stream opens.

The old long poll `/api/telemetry/notifications/wait` stays: phones on older
builds use it, and newer ones fall back to it while the stream is
unavailable (Android, below).

## UnifiedPush (other apps)

The Android app implements the distributor side of UnifiedPush AND_3
(`REGISTER`, `UNREGISTER`, `MESSAGE_ACK`; sends `NEW_ENDPOINT`, `MESSAGE`,
`UNREGISTERED`, `REGISTRATION_FAILED`; link activity for
`unifiedpush://link`).

- `POST /api/push/up/register` (person's key, `X-Device-Id`), body
  `{"app": "com.nextcloud.talk2", "token": "<connector token>"}` returns
  `{"endpoint": "https://jarvis.example.com/push/up<id>", "topic": "up<id>"}`.
  Stored in identity against the person and device.
  Registering the same app and token again returns the same topic. At most
  50 registrations per device. The endpoint's host is `JARVIS_HOST`.
- `POST /api/push/up/unregister` with the same body removes it. Without
  `X-Device-Id` (the web settings page) it matches app and token on any of the
  person's devices. Answers `{"status": "SUCCESS", "removed": n}`.
- `GET /api/push/up` lists the caller's registrations on all their devices
  (Settings screen): `{"status": "SUCCESS", "registrations": [{"device_id",
  "app", "token", "topic", "endpoint", "created_at", "this_device"}]}`.
- Identity keeps them in `UnifiedPushRegistration`; internal routes
  `POST /api/internal/push/up/register`, `POST /api/internal/push/up/unregister`,
  `GET /api/internal/push/up?username=&device_id=`.
- Messages arriving on an `up*` topic are handed to that app as `MESSAGE` with
  the raw body (already RFC 8291 encrypted by the sender).

## Preferences

Identity stores per person `{category: bool}` (`UserNotificationPreference`;
absent = default on, `admin` default on for admins and never on for anyone
else). `GET/PUT /api/users/me/notification-preferences`, served by identity
and proxied by the gateway: GET answers
`{"status": "SUCCESS", "preferences": {category: bool}, "locked": [...]}` with
the categories the person can change; PUT takes a partial or full
`{category: bool}` map (also accepted wrapped as `{"preferences": {...}}`) and
answers the same as GET. An unknown category or a non-boolean is a 422.
Settings shows one switch per category with a one-line description (labels
live in the clients).
Telemetry reads every category through identity's
`GET /api/internal/push/preferences` with a 60s cache.

### What a teen can and cannot turn off

A minor (`family_role` of `child` or `teen`) does not own their switches
outright. A parent chooses, per child, which categories are enabled or
disabled (`notification_disabled`, a JSON list of category ids switched off by
the parent) and which enabled categories the child may switch off for
themselves (`notification_toggle_allowed`, a JSON list of category ids). Every
category not in `notification_toggle_allowed` is locked for the child (on by
default, or off when listed in `notification_disabled`), and a PUT from the
child that tries to change a locked category is silently ignored (the whole map
is accepted, so the switches they do own work normally). The parent sets both
lists in Guardian / Devices' notification card; they live in the child's
`ScreenRules`. `family_safety` can never be disabled or unlocked (it stays
locked on for every minor, whatever the stored lists say), and `admin` remains
admin-only for everyone. An unreadable or corrupt stored rule can only lock
more, never less.

The GET answers carry `locked`: the category ids this person may not switch
(empty for grown-ups). The web client renders a locked switch disabled
with a lock note. `GET /api/internal/push/preferences` carries `locked` too,
and identity computes the effective map (`effective_preferences`) with
parent-disabled categories forced `False` and locked-on categories forced
`True`.
Android's channel list is not gated (channels exist for every category; the
web settings page is the shared control surface). Code:
`services/identity/push.py` (`locked_categories`, `MINOR_NEVER_TOGGLE`,
`_minor_disabled`, `_minor_toggle_allowed`), `services/identity/main.py`
(`notification_disabled` and `notification_toggle_allowed` validation in
`_clean_screen_rules`).

Identity also creates the person's topic on first use:
`GET /api/internal/push/topic?username=` (`user.push_topic`). Deleting a
person drops their preferences and registrations. Code:
`services/identity/push.py`.

## Action callbacks

`POST /api/push/action` (person's key) with `{"callback", "params", "reply"?}`
runs `PUSH_CALLBACKS[callback](request, params, reply)` from
`services/gateway/push_callbacks.py` as the caller; an unknown name is a 400.
Adding one is a single function decorated with `@push_callback("name")`.
`chat_reply` posts `reply` into Talk conversation `params.token` as the
caller (the chat page's send).

`guard_decide` and `more_time_decide` answer a child's request from the
notification as the parent who tapped: `guard_decide` takes `{"id", "approve"}`
and posts `POST /api/guard/requests/{id}`, `more_time_decide` takes
`{"id", "grant"}` and posts `POST /api/screen-time/requests/{id}`, both as the
caller (the same path as the routes), so identity's rule that only a parent may
answer still applies and the child hears the answer. The two parents each get
the notice with Approve and Disapprove (the recipients are identity's `notify`
list, never hardcoded).

`guard_unlock_decide` answers a locked child's device asking to be unlocked
(a family PC or the child's phone, `POST /api/guard/unlock-requests`): it takes
`{"id", "approve", "minutes"?}` and posts `POST /api/guard/unlock-requests/{id}`
as the caller. The notice reads "Approve N min" (the minutes asked) and "Deny";
both parents get it, tagged `guard-unlock:<child>`, and the answer replaces it
on every parent's phone. Identity refuses a device key and anyone who is not
the child's parent. A different length is chosen on the child's page in the app.

`voice_pending_decide` answers the notice a satellite's owner gets when
sentences were taught there as their voice before they had a voice profile
(docs/VOICE_RECOGNITION.md): `{"id", "approve"}`. "It was me" posts and "Not
me" deletes `/api/users/me/voice/pending/{id}` on identity as the caller, so
only the person they were taught for can approve them.

`raven_approve` and `raven_reject` follow Execute and Delete in Raven Ops:
admins only, whatever the mission type (a mission's owner is not enough), and
only while the mission is `pending`. Approve also refuses (409) a mission
whose `depends_on_mission_id` has not `completed` (the background worker
starts it when that one finishes). Each first claims the mission in identity
with one conditional status change, `POST /api/raven/missions/{id}/transition`
`{"from_status": "pending", "to_status": "queued"}` (or `"dismissed"` for
Reject; internal secret; 409 when the status is no longer `from_status`), so
two taps, or a tap and Execute, never enqueue it twice. A dispatch that fails
after the claim puts it back to `pending`. Code:
`services/gateway/raven_approval.py`.

## Android

All in `services/ui/android/app/src/main/java/com/jarvisos/app/`.

- `PushService`: the one foreground service (type `remoteMessaging`, the
  hidden "Background services" notice from `BackgroundNotice.java`). Started
  at sign-in (`TokenBridgePlugin.setCredentials`), app start and boot or app
  update (`BootReceiver`); stopped at sign-out. It holds
  `GET /api/push/stream` with `Authorization: Bearer <key>` and
  `X-Device-Id` (a random id made once per install, kept through sign-outs,
  `PushGateway.deviceId`). After every message it stores the ntfy id and
  reconnects with `since=<id>`; a drop retries from 2 s doubling to 5 min,
  sooner when the network comes back; 401/403 waits 5 min; a 120 s read
  timeout (no keepalive) counts as a drop. A new or removed UnifiedPush
  registration reconnects at once so the gateway streams the right topics.
- Stream unavailable: when `/api/push/stream` answers 502, 503 or 504 (push
  not configured, ntfy or identity unreachable), `PushService` reads the
  in-app outbox through the long poll
  `GET /api/telemetry/notifications/wait` instead (`PushFallback`, one poll
  loop, the same `show()` as the stream) and tries the stream again every 2
  minutes, or at once on a reconnect. Jarvis notices keep arriving;
  UnifiedPush messages wait in ntfy's 12h cache until the stream is back.
  The poll starts from when the stream last worked; when the stream resumes
  from its last ntfy id, notices the poll already showed are skipped by id.
- Credentials: changing the API key or the server (`setCredentials`)
  reconnects the stream at once, so it never runs on the previous account's
  key. When another person signs in, the previous person's Jarvis
  notifications are cleared (so none of their buttons can act as the new
  person) and each UnifiedPush registration moves to the new account (its
  app gets NEW_ENDPOINT; the old account's registration is removed with the
  previous key, unless the topic is the same; an app that cannot be moved
  gets UNREGISTERED).
- `PushEvent` parses stream lines. A message whose `topic` is `up*` goes to
  UnifiedPush (body base64-decoded when ntfy marks `encoding: base64`);
  anything else is a Jarvis notice (`PushNotice`), or shown as plain text
  under "Other notices" if it is not one.
- `PushNotifier` posts notices. Channels `jarvis_<category>` per category,
  grouped Family / Reminders / Home and system, with names people know
  (`PushCategories`); unknown categories use `jarvis_general` ("Other
  notices"); priority 5 uses `jarvis_urgent` ("Urgent alerts") whatever the
  category. Priority maps onto Android's (1 = min ... 5 = max); 1 and 2 are
  silent. The old `family_chat` and `family_notices` channels are deleted.
  A `tag` is the notification id, so a newer notice replaces the older one.
  `data.url` (an in-app path only) opens that page. Chat notices (category or
  kind `chat`, conversation from `data.token` or the `chat:<token>` tag) are
  grouped per conversation in a messaging-style notification, not shown while
  that conversation is on screen, and cleared when it is opened.
- Actions become buttons: `view` opens its url in the app; `callback` and
  `reply` go to `PushActionReceiver`, which calls `POST /api/push/action`
  with `{callback, params, reply?}`, the person's key and `X-Device-Id`.
  `reply` uses Android's inline reply; the notification is then updated (a
  chat shows the reply as the person's own line, another notice says "You
  replied"). A callback that worked clears the notification; a failure says
  so on it.
- `timer_sync` signals are stored, not shown: `LocalTimerStore` keeps the
  newest record per timer id (a monotonic `version` decides; a replay or an
  older answer is dropped), and `LocalTimerAlarms` arms AlarmManager for every
  active timer that has not fired yet (exact when the permission allows,
  inexact otherwise; re-armed at boot, app update and time/timezone changes,
  and whenever a sync lands). An alarm, or a
  timer set for this phone (`rings_phone` in the record), rings at its moment
  like the phone's own clock app: `AlarmManager.setAlarmClock`, the alarm
  stream at the person's own volume, vibration, and `AlarmRingActivity` over
  the lock screen with Stop, Snooze and +1 min, none of which need the phone
  unlocked. It does so with or without the server. Any other timer rings here
  only when the push stream or outbox has not answered for five minutes.
- What rings is one saved list, `AlarmRings`. A ring is a timer at one moment
  (`timer_id` and `occurrence`, the record's `expires_at`), so the phone's own
  alarm, the server's notice and the open page start one ring together, a
  notice that arrives after Stop stays quiet, and Stop on a repeating alarm
  leaves the next one scheduled. Two alarms at once ring one after the other.
  `LocalAlarmRingService` only sounds the first entry; if Android refuses to
  start it, a notification with its own repeating sound rings instead.
- An answer ends the ring on the phone at once and is queued as `timer_stop`,
  `timer_snooze` or `timer_add_minute` with the ring's `occurrence`; the queue
  survives a reboot and is sent when the server can be reached. A snooze also
  keeps a local copy that rings again without a connection, until the server's
  own new timer replaces it. A snooze sent late asks only for the time left.
- When a ring is answered on any device, everybody it rang for gets the
  data-only signal `timer_ring_ended` (`data.timer_id`, `data.occurrence`), and
  the phone, the open page and the browser end that ring and no other.
- Limits, by design: repeating alarms are re-armed by the server, so a phone
  that stays offline past the next occurrence does not ring the one after it;
  a timer missed by more than five minutes is logged as missed rather than
  ringing late.
- UnifiedPush: `UnifiedPushReceiver` (REGISTER, UNREGISTER, MESSAGE_ACK) and
  `UnifiedPushLinkActivity` (`unifiedpush://link`, returns an immutable `pi`)
  are disabled in the manifest and enabled only while someone is signed in.
  The caller is identified by `getSentFromPackage()` on SDK 34+ or the `pi`
  PendingIntent's creator; requests with invalid extras or no identity are
  ignored. Every REGISTER calls `/api/push/up/register`, which returns the
  existing topic or a new one (the registration may have been removed on the
  web page or from another phone), and answers NEW_ENDPOINT with it; only
  when the gateway cannot be asked is a stored endpoint sent again. With no
  stored registration a failure answers REGISTRATION_FAILED with `NETWORK`
  or `INTERNAL_ERROR`, and signed out with `ACTION_REQUIRED`. Each time the
  stream opens the phone compares its registrations with `GET /api/push/up`
  for this device: one the server no longer has is dropped and its app gets
  UNREGISTERED (AND_3: the distributor ended it; the app may register
  again), one whose topic changed gets NEW_ENDPOINT; nothing changes when
  the gateway cannot be asked. UNREGISTER, removal in Settings and sign-out send
  UNREGISTERED and call `/api/push/up/unregister`. Messages are delivered as
  MESSAGE with `bytesMessage` (1 to 4096 bytes) and the ntfy id as `id`,
  after binding the app's RAISE_TO_FOREGROUND service for 5 s when it has
  one. MESSAGE_ACK is accepted; messages are not resent. Registrations are
  kept on the phone (`UnifiedPushRegistration`, SharedPreferences
  `jarvis_unifiedpush`); the manifest `<queries>` makes connector apps
  visible.
- JS plugin (still named `ChatNotify` so web bundles and APKs of different
  ages match): `start`, `stop`, `setActiveConversation`, `appLabels`,
  `removeApp`, and the `open` event for notification taps.
- Settings (web and app): a Notifications section with one switch per
  category (`GET/PUT /api/users/me/notification-preferences`, the full map is
  sent on each change; `admin` shown to admins only; a note that SOS cannot
  be turned off). In the app, "Apps using Jarvis for push" lists
  `GET /api/push/up` with a Remove button per app.

## Senders

| Category | Sent by | When |
|---|---|---|
| chat | gateway `chat_notify` | new family message, Jarvis answer (Reply, Open); tag per conversation |
| call | gateway `proxy_talk_call` | somebody joined a family call: one notice per call, claimed by the first joiner for fifteen minutes; Open opens the calls tab |
| family_presence | geo `_notify_presence` | arrivals and departures (Map) |
| family_safety | identity `battery_alerts`, geo `safety`, gateway `family_safety` | low phone battery (below `LOW_BATTERY_PCT` and not charging; armed again only by charging or a reading of `LOW_BATTERY_PCT` + 5, and at most once a day per phone owner through `once`), arrived at or left a place marked important (school; admins choose the places), unusually long stop somewhere unknown, "On my way" (once per 5 min per person) and SOS (priority 5, once a minute per person; sooner is a 429 saying when) from the app; Find my phone from the watch (priority 5, rings the phone for a minute with a Stop action); a child's ask for an app permission or a blocked site reaches both parents with Approve and Disapprove buttons (`guard_decide`); a request for more screen time reaches both parents (`more_time_decide`); a locked device asking to be unlocked reaches both parents with Approve N min and Deny (`guard_unlock_decide`) |
| guardian_apps | telemetry `app_catalog`, gateway `ask_a_parent` | a child's newly installed app is flagged at the parents' level (priority 5 for a self-harm or exploitation concern, which always comes through even with this off), and a child's request to install (`app`) or unblock (`app_unblock`) an app reaches both parents with Approve and Disapprove buttons (`guard_decide`); the request notice is replaced with the verdict once the Play listing and review are in |
| leave_by | execution `leave_by` | time to leave for an event with a location (tag per event) |
| calendar | execution `calendar_reminders` | event reminders, `reminder_minutes` before (calendar settings, default 30, 0 = off); all-day events at 8:00 on each of their days; in the person's `timezone` calendar setting, else the household's |
| timers | automation / execution `notify_timer_done` | timer or alarm done, tag per timer (Stop, Snooze, +1 min: callbacks `timer_stop`, `timer_snooze`, `timer_add_minute`). The Snooze button names the length it will use - the alarm's own `snooze_minutes` when it was created, else the person's default from Identity (9 minutes until they choose, 1-120) - and the notice carries the alarm's `alarm_content` so a snoozed alarm resumes the whole experience (weather, calendar, funny line, chime, music, spoken message) rather than a bare title. Stop and Snooze reach every device the alarm targeted, not just the phone |
| bible | bible `reminders` | daily reading reminder |
| games | gateway, the score proxy and the games encouragement loop | encouraging notices for family game nights, a personal best or top rank, rematches after a dethrone, and an open multiplayer room to join |
| reports | telemetry `deliver_notice` | scheduled report ready or failed |
| home | execution `home_alerts` (Home Assistant) | doorbell, motion while nobody is home, garage open too long, door unlocked at night, washer or dryer done, water leak (priority 5); only entities mapped in the `home_alert_entities` setting, to everyone or the people listed |
| weather | execution `weather` (Open-Meteo, docs/WEATHER.md) | a `weather_reminders` rule met within its window (rain, snow, freeze, heat, wind), once per episode, to the people listed or everyone; a built-in storm or event spell (thunderstorms, heavy rain, snow, freezing rain, high gusts, extreme heat or cold, a big temperature drop), with one changed or all-clear notice when it moves by more than two hours or goes away; and each person's morning outlook once a day; tags per rule or event |
| weather_warning | execution `weather` (US National Weather Service, docs/WEATHER.md) | an active official warning at home: Extreme, Severe and Moderate are announced, Minor and Unknown are held for the morning outlook; one notice per alert id, again on an upgrade, and one quiet ended note when it expires or is cancelled. An Extreme warning bypasses quiet hours; the others wait until 7 AM |
| jobs | gateway `notices` / execution | song generated, picture improved, audiobook converted (Open) |
| raven | gateway `notices` | mission finished (to its owner), mission needs approval (to `@admins`: Approve, Reject) |
| app_updates | gateway `notices` | new APK published (once per build; `audience: parents`) |
| health | geo | daily step goal reached, weekly summary |
| health | health | a shared fast began or ended (pray with them); hours of prayer and "fast complete" while fasting |
| admin | gateway background worker, logging, control_plane, `deploy_remote.sh`, `scripts/notify_admins.sh` | service down (2 failed checks in a row) or back up; error spike (more than `alert_error_spike_threshold` errors in 5 min, or one error more than `alert_error_repeat_threshold` times, once per 30 min per error); deploy finished or failed (with the step); disk nearly full (below `alert_disk_free_percent`) or recovered; desktop GPU services unreachable for `alert_desktop_down_minutes` or back; an HTTPS certificate in `alert_tls_hosts` near expiry (`alert_tls_days`) or invalid, or renewed; home network (control_plane `router_monitor`, docs/NETWORK.md): internet down or back, router unreachable or restarted, one device crowding a Wi-Fi channel, a congested channel, a device reconnecting over and over, DHCP pool, connection table or router memory nearly full. Backup failed: the stack has no backup job; one added later calls `notify_admins.sh` on failure |

Telemetry delivers `admin` notices to admins only: `@admins` expands to the
current admins, and an `admin` notice addressed to anyone else is dropped
(`"dropped": "not_admin"`) unless that person is an admin.

Admin notices replace by tag: `admin:service:<name>`, `admin:desktop`,
`admin:errors:<fingerprint>`, `admin:disk:<disk>`, `admin:deploy`,
`admin:network:<check>`. Details in
`docs/BACKGROUND_JOBS.md` (Admin alerts).

## Event journal

Telemetry keeps a small persisted journal of Jarvis's own recent events: every
notice sent (time, recipients, category, title, bounded body, deep link, sender
module and audience) plus the other Jarvis events that flow through it: family
game scores and high scores, Raven missions started, finished or failed, app
updates published, weather notices, reminders, chores and calendar notices, and
device-control notices.

- Every notice passes through `POST /api/telemetry/notify`, so each notice that
  reaches a person's outbox is journaled. `JarvisEventsQuery` (the assistant's
  `JarvisEventsQuery` tool) reads the journal with filters for kind, time range,
  person and game name.
- Private Chat and Beloved (see [BELOVED.md](BELOVED.md)) are never stored and never queryable: they are
  filtered out by category, sender module and the private/beloved flags on the
  notice, and there is a test that proves it.
- Retention is bounded: rows older than 30 days are purged, and each journal set
  is capped at the most recent rows.

### Audiences

Every journaled row has one audience. The notice kind is checked first, then the
sender module, then the category. Anything unlisted is `personal`, so a new
notice is private to its recipients until someone classifies it.

| Audience | Who sees it |
| --- | --- |
| `family` | Every family member, children included. |
| `personal` | Only the notice's recipients. |
| `parents` | Only parents (the identity family role `father` or `mother`). |
| `admin` | Only administrators. |

| Category | Audience |
| --- | --- |
| `games`, `bible`, `calendar`, `weather`, `weather_warning`, `home` | `family` |
| `admin`, `app_updates`, `raven` | `admin` |
| `guardian_apps` | `parents` |
| `chat`, `call`, `family_presence`, `family_safety`, `garden`, `health`, `jobs`, `leave_by`, `memories`, `reports`, `timers`, `general` | `personal` |

| Kind | Audience |
| --- | --- |
| `game_score`, `game_rematch`, `game_invite`, `game_suggest` | `family` |
| `bible_reminder`, `bible_study`, `bible_group_invite`, `bible_quiz_nudge`, `bible_reengage` | `family` |
| `chore_done`, `chore_answer` | `family` |
| `calendar`, `weather`, `weather_alert`, `weather_event`, `rain`, `home` | `family` |
| `weather_outlook` | `personal` |
| `concern`, `blocked_site`, `app_flag`, `recap`, `talk`, `tamper` | `parents` |
| `guardian_request`, `guardian_alert`, `unlock_request`, `screen_time_request` | `parents` |
| `chore_check`, `chore_voice` | `parents` |
| `admin`, `app_update` | `admin` |
| Every other kind, including `find_phone`, `device`, `unlock_decision`, `guardian_decision`, `screen_time_bonus`, `screen_time_decision`, `screen_time_refresh`, `fast_shared`, `fast_complete`, `fast_prayer`, `garden_*` and `timer` | `personal` |

The sender `telemetry.guardian` is also `parents`. This is the one mapping the
code uses (`services/telemetry/store.py`, `JOURNAL_AUDIENCE_KINDS`,
`JOURNAL_AUDIENCE_SENDERS` and `JOURNAL_AUDIENCE_CATEGORIES`).

Visibility when a person queries the journal:

- Everyone sees `family` events plus their own `personal` ones.
- A parent also sees `parents` events.
- An administrator also sees `admin` events.
- A child sees family events (a sibling's score, the Bible reading reminder)
  and their own personal events, never another person's personal events, never
  parents events and never admin events.
- `person` narrows the query to one person, and only the viewer themselves or an
  administrator may name someone else.

Game questions read the live board too. Score events exist only when a score
notice was sent, and people can turn those notices off, so a question about who
has the high score in a game (or a query with `kind: game_scores` or a `game`)
also reads the current family game leaderboards and returns them as current
standings alongside the journal events.


Scripts and cron jobs on the server notify admins with
`scripts/notify_admins.sh "<title>" "<body>" [priority] [tag]`. It posts
`{"user": "@admins", "category": "admin", ...}` from inside the telemetry
container, which already holds `INTERNAL_SECRET`, so the secret never appears
in a command line or log. (`"user": "@admins"` fans out to every admin.)

## Alarms: personal, household and for a child (shipped)

Timer/alarm notices (`notify_timer_done`, category `timers`) now have three
audiences, all with the same Stop / Snooze 5 min / +1 min callback buttons
(`timer_stop`, `timer_snooze`, `timer_add_minute`):

- **Personal** (`scope: user`): one notice to the owner, as before.
- **Household** (`scope: household`, admin-created): one notice per member
  with a per-member `once` key, as before.
- **For a member** (`target_user` set, e.g. a parent's alarm on a child's
  phone): the notice goes to the **target member's** topic (their phone rings
  via `ring_phone`/ntfy push) *and* to the creator, each with their own
  `once` key, so either can stop or snooze it. The callback params keep
  `target_user`, so a snooze or +1 min re-sets the alarm for the same member.

The Alarms page (`/alarms`) rings expired alarms in-app through the shared
ring state (`services/ui/src/lib/ringingAlarms.ts` + lib/chime's singleton),
so the page, the dashboard widget and the Family tab never double-ring, and a
Stop on one surface silences the others. Member phone targets are
`phone:<username>` ids from `GET /api/communication/timers/devices` (parents,
guardians and admins only); they ring by push notice and are never treated as
hardware speakers.

The Android app rings from the push notice itself (native
`PushNotice`); background/local scheduling with the OS alarm service is a
separate local-device job — it should keep `target_user`/`target_devices`/
`scope` consistent with these payloads and report rings through the same
store. Tests: `services/execution/tests/test_timer_target_user.py`,
`services/gateway/tests/test_push_callbacks_timers.py`,
`services/ui/src/test/Alarms.test.tsx`.
