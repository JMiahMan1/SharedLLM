# Roles and shared devices

Admin is all or nothing: an admin manages accounts, credentials, server
settings and every device. Roles give someone part of that, such as running
the house's devices, without the rest.

## Devices can be shared

A Home Assistant device can be assigned to several people. Assigning it to
one more person never takes it from anyone else, and removing someone leaves
the others. `DeviceAssignment` holds one row per (device, user).

- **Device control widget:** open a device; anyone who can assign devices
  sees "Who can use it", one checkbox per person.
- **Admin > Users & Devices > Device Assignments:** add a device for a person;
  each row is one person's use of one device, removed on its own.
- **Voice:** a device used by exactly one person (besides the household
  account) still tells Jarvis who is speaking. A shared device does not, so
  the request falls back as if no device were named.
- **Rediscovery:** Gateway's entity discovery grants the discovering user any
  entity they lack, and never undoes an admin's revoke.

## Permissions

A role is a set of these, each checked in code
(`services/identity/roles.py`):

| Permission | Lets someone | Enforced in |
|---|---|---|
| `devices.use_all` | control every device that is not locked | Identity's `all_unprotected`, read by `services/execution/entity_access.py` |
| `devices.use_locked` | control locked devices too | Identity lists every locked entity as permitted for them |
| `devices.assign` | choose who can use each device | `POST /api/users/devices`, `DELETE /api/devices/{id}`, revoke; they also see every assignment |
| `devices.lock` | lock and unlock devices and set who may use a locked one | `/api/entity-protection` |
| `family.manage` | set family roles, mother/child links and household sharing | `/api/users/family`, `/api/users/{username}/family` |
| `entities.weather` | view and use weather, sunrise, sunset and solar entities | entity scope granted by roles (auto-member Weather role) |
| `services.chat` | use chat and the AI assistant | gateway service-access guard (resolved by Identity) |
| `services.guardian` | use Guardian safety and guidance features | gateway service-access guard (resolved by Identity) |
| `services.beloved` | use Beloved relationship features | gateway service-access guard (resolved by Identity) |
| `services.mail` | use mail | gateway service-access guard (resolved by Identity) |
| `services.studio` | use Studio and workspaces | gateway service-access guard (resolved by Identity) |
| `services.media` | use music, video and media | gateway service-access guard (resolved by Identity) |
| `services.arcade` | use arcade and games | gateway service-access guard (resolved by Identity) |
| `services.home` | use HomeHub and home controls | gateway service-access guard (resolved by Identity) |
| `tasks.*` | have Jarvis do one kind of task, see [Tasks](#tasks) | execution (`require_task`) and the gateway's tool runner |

Admins hold every permission without a role. A user can hold several roles
and gets everything they add up to.

## Tasks

A role can also say what Jarvis may do for the people who hold it, whether
they ask by voice, in chat or tap it in the app:

| Permission | Lets someone |
|---|---|
| `tasks.look_up` | look things up: lists, calendar, notes, the web, the Bible and house history |
| `tasks.home` | switch things in the home: lights, heating, scenes and the vacuum |
| `tasks.media` | play music, books and video |
| `tasks.timers` | set, pause and stop timers |
| `tasks.messages` | announce, drop in and send messages |
| `tasks.lists_add` | add to lists, calendar, notes and chores, and tick things off |
| `tasks.lists_change` | delete or rewrite lists, calendar, notes, chores and messages |
| `tasks.device_settings` | change how a device is set up: its options, groups and automations |
| `tasks.files` | work with files, code and workspaces, and make pictures and audio |
| `tasks.system` | change the system: settings, accounts, updates and restarts |

- **No task ticked means no limit.** Roles made before tasks existed name
  none, so nobody lost anything when tasks arrived. Tick one and only the
  ticked tasks are allowed.
- Someone with several roles may do the tasks of all of them. A role without
  tasks does not lift a limit another role sets.
- Tasks come on top of the other rules, they never replace them: a locked
  device, a child's chores or an admin-only tool stay as strict as they were.
- Admins may do every task.
- A refused task is answered in words ("Your role does not include that"), and
  Jarvis is told in advance what the account may not do, so it does not offer it.

Which tool and action belongs to which task is one table,
`services/common/task_permissions.py`. A tool or action that is not in it
counts as "change the system", so a new one starts out closed for everyone
who is limited; `services/execution/tests/test_task_permissions.py` fails
until it is given its place.

## The household account

A speaker or wall display that does not recognise who is asking acts as the
**Household** account. It is a real account under Admin > Users & Devices,
with the badge "Shared devices" (`services/identity/household_account.py`).

- **Logins:** it is made with copies of the default user's shared logins (Home
  Assistant, Nextcloud, Audiobookshelf, Music Assistant and Skylight). Never
  the source code, mail or router logins. A login that changes on the default
  user changes here too. One an admin changed or cleared on the household
  itself stays that way.
- **What it may do:** its own role, **Household**: look up, switch, play,
  timers, messages and adding to lists. An admin can untick any of these.
  Deleting, rewriting, device settings, files and the system cannot be ticked:
  the page greys them out and the API refuses them (422).
- **Never:** an admin, signed in to, given a password or another role,
  deleted, or counted, listed or notified as a member of the family.
- Which devices it may switch is a separate choice: Admin > Users & Devices >
  Voice satellites (`household_device_access`).

## Family roles

Every account also carries one family role: `father`, `mother`, `child`,
`teen`, `adult_child` or `other`. Father and mother are relationships, not
permission grants by themselves; an admin father and a Home manager mother
get their powers from `is_admin` and `family.manage` respectively.

| Family role | What it adds |
|---|---|
| Father | nothing by itself; the account is normally also an admin |
| Mother | every device permission plus `family.manage` |
| Child / Teen | circle activity sharing stays on and cannot be turned off |
| Adult child | `devices.use_all`; may turn activity sharing off |
| Other | nothing; a guest or an account without a family role |

- A child or teen may be linked to one `mother` account. That link is what a
  parent uses to reach their health and activity sharing under the minor
  rules; it is set on the member, not by the child.
- Activity sharing for a minor is **circle-on and locked**: `sharing_locked`
  is returned with the sharing settings, and the API refuses to disable it.
  An adult child can opt out like any other adult.
- Cycle tracking stays private even inside the circle. A minor can share it
  only with the mother linked to their account.
- Each family role is also a built-in role in the role list (`Father (admin)`,
  `Mother`, `Teen`, `Adult child`, `Child`), seeded at startup. Setting a
  person's family role adds the matching role and removes their other family
  roles, so the role list always shows who is a mother, a teen and so on, and
  changing what a family role allows changes it for every member of that role.
- Manage relationships in **Admin > Users > Family** (admins) or in
  **Settings** for a Home manager / mother.

| Endpoint | Who | What |
|---|---|---|
| `GET /api/users/family` | admin or `family.manage` | family roster: username, display name, family role, linked mother, minor/sharing locks |
| `PATCH /api/users/{username}/family` | admin or `family.manage` | `{family_role, mother_username, clear_mother}`; a mother cannot edit parents/admins or promote to father/mother |

## Default roles

Seeded on start when missing. They can be renamed and their permissions
changed, but not deleted.

| Role | Permissions |
|---|---|
| Father (admin) | none by itself; the account is normally an admin |
| Mother | every device permission plus `family.manage` and full household service access |
| Adult child | `devices.use_all` and full household service access |
| Teen | `devices.use_all` and full household service access |
| Child | `services.guardian` only (Guardian-limited), plus only the devices assigned to them |
| Home manager | every device permission plus `family.manage` and full household service access |
| Family member | `devices.use_all` and full household service access |
| Guest | `services.chat` only (chat-only), plus only the devices assigned to them |
| Chat only | `services.chat` only |
| Guardian only | `services.guardian` only |
| Weather | `entities.weather` (auto-member for everyone) |
| Household | the tasks look up, home, media, timers, messages and add; held only by the household account |

## Managing roles

Admin > Users > Roles lists every role with what it allows and who holds it.
New role, or tap one to change its name, description, permissions and members.
The permissions are grouped: tasks, parts of Jarvis, devices and more.
Only admins manage roles; changes are in the account audit log (`role.create`,
`role.update`, `role.delete`, `user.roles`).

| Endpoint | Who | What |
|---|---|---|
| `GET /api/users/roles` | admin | `{permissions: [{key, description}], household_permissions: [...], roles: [...]}` |
| `POST /api/users/roles` | admin | `{name, description, permissions}` |
| `PATCH /api/users/roles/{id}` | admin | same body; 422 for the Household role with more than `household_permissions` |
| `DELETE /api/users/roles/{id}` | admin | 409 for a built-in role |
| `PUT /api/users/{username}/roles` | admin | `{role_ids: [...]}` replaces the user's roles |
| `GET /api/users/me` | anyone | now includes `role_ids` and `permissions` |

## Delegated per-service permissions (SSO bundle)

Service access is delegated through the same role/permission system. Identity
resolves the effective permission bundle once per `/api/resolve` call and
returns `permissions`, `role_ids`, and `service_access` (the `services.*`
allowlist, or `null` for legacy unrestricted accounts with no service
permissions configured). The gateway enforces the bundle centrally by route
area so a chat-only guest or a Guardian-limited kid gets the same rule on
every request with one sign-in.

- `service_access: ["services.chat"]` means chat-only.
- `service_access: ["services.guardian"]` means Guardian-limited.
- `service_access: null` means no explicit service allowlist is configured
  (backward-compatible unrestricted). Adding any `services.*` permission
  makes the bundle an explicit allowlist.
- Admins always receive the full service bundle.

## Limits

- Device, family-management, per-service and task permissions exist.
  Other admin pages (users, network, services) stay admin-only. A Home
  manager manages family links from Settings, not from the Admin page, which
  only admins open.
- Entity Protection has a management screen (`EntityProtectionPanel`, wired
  into the Admin page), but the Admin page is admin-only, so someone with
  `devices.lock` can lock through the API but has no screen for it unless
  they are an admin.
