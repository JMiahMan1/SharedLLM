# Family Chat: plan

Status: **built, not switched on yet** (see phase 5 of the order of work). Proposed on 2026-11-28 to replace Nextcloud Talk; updated 2026-12-19 with the internal-chat parity, UI, and parents-only Beloved requirements.

## Goal

A native Jarvis family chat that replaces Nextcloud Talk with an internal, in-app chat system modeled on the architecture Beloved uses for its private chat. It is built for the whole family rather than couples, rooted in a biblical worldview, and wired into the rest of Jarvis OS. It must keep every family-chat feature described below while improving the day-to-day UI experience.

**Beloved is not part of family chat.** Its secure couple chat and couple features stay in the existing sealed, parents-only space and move into their own standalone app just for parents (see [BELOVED.md](BELOVED.md)). Family chat must not list, open, or mix Beloved conversations, and children and guests must never see the Beloved app.

What prompted it: Talk makes whoever creates a room its owner. That is why a child (Noah) shows as "Admin" in the family group: `participantType` 1 or 2 is shown as "Admin" in `ConversationInfo.tsx`, mapped in `services/execution/handlers/talk.py`. In a native chat, roles come from Jarvis family roles instead.

## What Talk does today (all of this has to be replaced)

- **Conversations and messages:** one-to-one and group chats, edits, deletes, reactions, @-mentions, polls, read markers and unread counts (`services/execution/handlers/talk.py`).
- **Media:** photos, files and voice messages.
- **Rich content:** cards and games posted into chat.
- **Notifications:** a background worker turns new Talk messages into phone notifications (`services/gateway/background_worker.py`, `chat_notify.py`).
- **Offline chat:** phones swap messages over Bluetooth LE without Wi-Fi and hand them to Talk later (`services/gateway/family_mesh.py`).
- **Jarvis tools:** the assistant's chat tool (`TalkRequest`) and Guardian's "parent talks to child" (`POST /api/guardian/talk`) both go through Talk.
- **Not affected:** calls. Jarvis already runs its own WebRTC calls (`/api/communication/calls/ws`, `services/ui/src/context/CallContext.tsx`).

## Internal-chat requirements (added 2026-12-19)

- **Move off Nextcloud Talk completely.** Remove Talk as the family-chat backend, owner model, notification source, and UI dependency once parity is reached. Do not add a parallel Talk fallback to the long-term chat UI.
- **Internal chat system like Beloved's.** Use the in-app/household chat pattern behind Beloved's private chat as the implementation model: a household-hosted chat service with its own storage, APIs, WebSocket live updates, push notifications, and UI, extended for family roles, group rooms, moderation, media, and kids/guest safety. No third-party chat-as-a-service.
- **Keep every Talk-era feature.** Preserve one-to-one and group chats, edits, deletes, reactions, @-mentions, polls, read markers, unread counts, photos/files/voice notes, rich cards and games, ntfy/UnifiedPush phone notifications, offline BLE mesh hand-off, the Jarvis chat tool, and Guardian's "parent talks to child" flow. Calls remain on the existing WebRTC path.
- **Improve the UI experience.** Replace the Talk-shaped composer and conversation view with a cleaner mobile-first UI: clear room/conversation list with unread counts, fast room switching, modern message composer with attachment and voice-note controls, better message grouping and date separators, visible reply/edit/reaction affordances, calm parent/child role cues, search, pinned messages, accessible labels/keyboard navigation, and consistent loading/empty/error states. Keep the existing Family Hub design system and touch-target rules.
- **Data migration and cutover.** Provide a Talk import/export path for history and media if the history decision says to keep them, run a short dual-read verification period, switch every integration (notifications, Jarvis tool, Guardian, BLE mesh, cards/games) to the internal service, then retire Talk configuration and routes.
- **Beloved split.** Remove Beloved from all family-chat navigation, room lists, and messaging surfaces. Keep Beloved's E2EE private couple chat and couple features inside a dedicated parents-only app experience with its own entry point and app styling; never expose it to children or guests.

## Design

- **A new local `chat` service**, built like the other services: SQLite storage, internal-secret protected, behind the gateway. Live updates over a WebSocket; phone pushes through the existing ntfy/UnifiedPush setup. **No external services, and no online models.** Reuse the internal chat/sealed-record patterns proven by Beloved where they fit, while keeping family-chat roles, search, and moderation explicit.
- **Roles come from Jarvis family roles, not "whoever created it owns it":**
  - **Parents** are admins in every family room: they add or remove people, pin messages, delete, and moderate.
  - **Children** are members. They can start chats, but parents are added to any group a child is in, and children can't remove parents or delete family rooms.
  - **Guests** (extended family and others) see only the rooms they're invited to; see [Guests](#guests).
- **Media:** photos and videos come straight from the phone gallery. They are **not end-to-end encrypted**. Photos, videos, voice notes and files are stored in **Nextcloud with the household account's login**, the way camera recordings are (decided 2026-12-24); the chat service keeps the messages, thumbnails and who may open a file, and hands files out itself, so nobody needs a Nextcloud account of their own to see one. With an optional "save to my gallery".
  - Done on the server (2026-12-25): `POST` and `GET /api/chat/rooms/{room}/files`. One folder per room under `CHAT_FILES_FOLDER` (default `Jarvis/Family chat`), at most `CHAT_FILES_MAX_MB` per file (default 100). Only members of the room can open a file, pictures get a small preview, web pages and drawings are only ever downloaded, and deleting a message deletes its file (it goes to Nextcloud's own trash). Without Nextcloud the chat works, only files are refused.
- **The private chat is not part of this.** Its messages and files are encrypted on the phone and stay in the gateway's own store. They never go to Nextcloud.
- **Privacy:** messages are kept on the household server. When an account is deleted, the new service gets the same `POST /internal/users/{username}/purge` endpoint as the other services, so its data is removed with the account and the orphan sweep covers it.

## Guests

Guests get **only the chat rooms they're invited to and nothing else in Jarvis**, and **parents control every link between a guest and a child**.

### Who a guest is

People outside the household: grandparents, aunts and uncles, cousins, godparents, possibly a church small group. They are not Jarvis users and never see the rest of Jarvis OS.

### Account and sign-in

- **A guest exists in the chat service and nowhere else** (changed 2026-12-25; it was going to be an account in Identity). There is no account and no key any other service accepts, so no other part of Jarvis has to remember to keep a guest out.
- **Invite only.** A parent creates an invite naming the person and the rooms. The guest gets a **single-use link** (email or text) that expires in 7 days, and is signed in with it. After signing out, on a new phone or after 30 days away, a parent makes a new link. No open sign-up, nothing to guess. A passkey, or a code by email, comes with the guest page.
- **Where guests use it:**
  - **Phone or computer:** a **chat-only web app** at a guest address on the household domain. It is a separate, minimal page, not the full Jarvis app.
  - **Phone add-on (optional):** install it as a home-screen app for notifications.
  - **Jarvis app (later):** an optional guest mode that shows only the chat.

### What a guest can do

- **Read and post** in the rooms they were added to: text, photos, voice notes, reactions, prayer requests, devotion replies.
- **Find people:** only the names and avatars of people in their shared rooms. No family directory, locations, calendars, health, chores, or anything else.
- **Not use Jarvis's assistant:** no tools, no voice, no Raven. This keeps household data out of reach and everything local.
- **Not run the room:** no creating rooms, adding people, pinning, or deleting other people's messages.

### Guests and children

- **Group rooms:** a guest can be in a group with children only when a parent added them, and parents are always in that group.
- **Private messages between a guest and a child:** off by default. A parent can allow it per pair (e.g. Grandma ↔ Noah) and switch it off at any time.
- **Guardian:**
  - A child's messages in guest rooms follow the same Guardian policy as the rest of the family chat (see decision 2 below).
  - Parents can see which guests can reach which child.
- **Pausing or removing a guest:** parents can mute or remove a guest instantly. Removal ends their sessions straight away.

### Notifications and privacy

- **Notifications:** guests get push through their own notification channel, with email as a fallback for people who never open the app. Notifications show the room name and sender only, never message text, unless the guest opts in on their own device.
- **Media:** stored like the family's (Nextcloud, household account), handed out by the chat service. Guests can download what's in their rooms, unless the "view-only photos of the kids" option is on (decision G3).
- **When a guest is removed:**
  - **Their messages stay** in the room's history, labeled "(former guest)". A parent can choose to delete them instead (decision G4).
  - **Their account and personal data are deleted.**

### Security

- **Rate limits and storage caps** on guest accounts.
- **Re-sign-in for long-unused guests:** after a long period of inactivity (e.g. 90 days), guests must sign in again.
- **Every invite, join and removal is recorded in the audit log.**
- The guest address is only for chat, so even a misconfigured route can't expose the main Jarvis API.

### Guest decisions

Decided 2026-12-24: guests are allowed, and locked down as far as possible. Everything not named here is refused.

- **G1.** Sign-in only through a parent's single-use invitation, then a passkey, or a code sent by email. No open sign-up, no password reset by others, sessions end after 30 days without use.
- **G2.** Private messages between a guest and a child are off. Only a parent switches them on, for one pair, and sees that they are on.
- **G3.** Pictures are view-only for guests: no download button and no address that works outside their own session.
- **G4.** Messages of a removed guest stay, labeled "(former guest)"; a parent can delete them.
- **G5.** Only family and friends a parent invites by name. No groups from outside.
- **Done on the server (2026-12-25):** `services/chat/guests.py` and `services/gateway/guest_routes.py`. Parents invite, pause and remove guests and allow private messages per child (`/api/chat/guests`). Guests read their rooms from the moment they were invited, write text, react, mark as read and look at pictures (`/api/guest`). The session is a cookie no script can read. Every invitation, sign-in, removal and permission is noted and shown to the parents. The guest's page (`/guest`) starts instead of the app, so nothing of the app runs around it; it reads back, writes and leaves. The parents' page (`/family/guests`) makes links for one or more group chats, pauses, takes back and switches private messages with a child, and says a change was made only when the server made it. Open: a passkey, photos and voice notes from guests, notifications.
- **Server side:** a guest session reaches the chat routes of its own rooms and nothing else. To every other route it is a stranger without a login, and a test walks the chat's routes to prove it. No search over people, no assistant, no files from elsewhere, limits on requests and uploads, every invitation, sign-in and removal in the audit log.

## Built into Jarvis

- **Voice:** "tell the family dinner's ready", "read my new messages", and announcements to the house speakers.
- **Assistant and Raven:** a family-chat tool replaces `TalkRequest`.
- **Cards** that open the right page: calendar events, chores (claim or done), the meal plan, the shopping list, shared locations.
- **Guardian:**
  - the "parent talks to child" feature moves to the new chat
  - lock and unlock notices
  - kids' screen-time requests appear in a parents' chat
- **Offline chat:** the Bluetooth hand-off (`family_mesh.py`) delivers to the new chat instead of Talk.

## Biblical-worldview features

- **A family devotion thread:** a verse of the day from the Bible service, in NKJV, with a short reflection and a place for everyone to respond.
- **Prayer requests:** post one, others tap "praying", mark it **answered**, and keep a history of answered prayers.
- **Scripture links:** references like "John 3:16" become verse cards automatically.
- **Encouragement:**
  - prompts on birthdays and milestones
  - a weekly "how can we pray for you"
  - memory-verse challenges for the kids, optionally tied to Guardian earned time
- **Rhythms:** optional quiet hours on the Lord's Day or during family devotions, and seasonal series such as Advent.
- **Kind speech for kids (optional and gentle):** a nudge before sending something harsh, in the spirit of Ephesians 4:29, never blocking the message.

## Phases

0. **Beloved split (can land independently):** remove Beloved from family-chat surfaces, promote it to its own parents-only app entry/layout, and verify its existing E2EE private chat and couple features stay isolated.
1. **The basics:** the internal service (modeled on Beloved's in-app chat), one-to-one and group chats, roles, live updates, push, and read state.
2. **Media and features:** photos and videos, voice notes, reactions, replies, edits, polls, pins, search, plus the UI improvements.
3. **Jarvis integration:** voice, the assistant tool, cards, Guardian, offline chat.
4. **Faith features:** devotions, prayer requests, verse links, encouragement, rhythms.
5. **Moving off Talk:** import Talk history and media per the history decision, verify parity side by side, switch every integration, then retire Nextcloud Talk routes/configuration.
   - **Built:** the copy of the old messages (`services/gateway/talk_import.py`, `services/chat/importer.py`). An admin starts it with `POST /api/chat/import/talk`; it only counts unless `{"dry_run": false}` is sent, and `GET` shows the progress. Each room is copied once with its members, senders, times, replies, edits, reactions and read marks. Starting it again adds only what is new. Talk is only read. Private chats are never copied.
   - **Built:** the family chat on our own service. `handle_talk` (`services/execution/handlers/talk.py`) keeps games, polls, cards, voice messages and Jarvis' answers; it asks either Talk or our chat service through one object. `services/chat/talk_shape.py` answers in Talk's shape, so the page, the phones and the notices need no change. `services/execution/handlers/family_chat.py` connects the two.
   - **Switching:** the setting `family_chat_backend` is `talk` (default) or `own`. It takes effect within ten seconds, without a restart. Before switching to `own`, start the copy once more, so that nothing written in the meantime is missing. Messages keep the numbers they had in Talk, so links and read marks still fit.
   - **When the chat service does not answer,** the person is told so. A message is never written to Talk instead, and the last known choice stands while the settings cannot be read.
   - **Next:** switch over, watch it in daily use, then retire the Talk routes.

## Decisions to make

1. **Talk history (decided 2026-12-24):** the old messages and their files are copied over; Talk itself is left as it is.
2. **Guardian and kids' messages:** Guardian already reviews children's messages from their phones for concerns. Should it also review the family chat, or should the family chat be off-limits to that?
3. **Who's in it (decided 2026-12-24):** the household, and guests a parent invites, locked down (see [Guests](#guests)).
4. **Kind-speech nudge:** yes or no, and for kids only or everyone?
5. **Devotion thread:** who posts it (Jarvis automatically, or a parent), and when?
6. **Beloved (decided 2026-12-19):** removed from family chat entirely; its secure couple chat remains separate inside its own parents-only app. Decision 6 is no longer open.
