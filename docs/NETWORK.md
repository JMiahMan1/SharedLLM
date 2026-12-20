# Home network monitoring

Jarvis watches the home network through the OpenWrt router and tells admins
when something goes wrong: the internet dropping, a Wi-Fi channel crowded by
one device, a device that keeps falling off Wi-Fi. Admin > Network shows the
same picture live, with each device's data use, a traffic chart, internet
outages and the router's log.

It came out of an outage on 2026-10-15: TVs and smart devices on the 2.4 GHz
"Devices" Wi-Fi kept losing the internet while the Jarvis server, on the same
channel over a slow Wi-Fi link, spent hours downloading images. Nothing said
so at the time, and the router's in-memory log was gone by the next day.

## Pieces

| Where | What |
|---|---|
| `services/control_plane/router_client.py` | Read-only client for the router's ubus JSON-RPC API over HTTPS, with certificate pinning |
| `services/control_plane/router_monitor.py` | Every minute: one snapshot of the router, the internet check, the alert rules, storage in Redis |
| `services/control_plane/network_routes.py` | `/api/network/status`, `/check`, `/log`, `/usage`, `/sites`, `/sites/devices`, `/outages`, `/devices` (GET/PUT/DELETE, internal secret) and the monitor thread |
| `services/gateway/network_routes.py` | The same under `/api/network/*` for admins only, plus `PUT /api/network/settings` |
| `services/identity` | The router login on the system user: `router_url`, `router_user`, `router_pass` (encrypted), `router_cert_sha256`; read back only by `GET /api/internal/router` |
| `services/ui/src/components/admin/NetworkPanel.tsx` | Admin > Network |
| `scripts/router_setup.sh` | Creates the router account and hands its password to Jarvis |

## Setting it up

Run, from a machine that can ssh to the router and the Jarvis server:

```
scripts/router_setup.sh root@<router> <ssh-port> <user>@<server> /home/<user>/SharedLLM
```

It saves a configuration backup to `~/Desktop` first (`sysupgrade -b`), then on
the router:

- writes `/usr/share/rpcd/acl.d/jarvis-monitor.json`, an ACL that can only
  read: `system` info and board, `network.interface` dump, `iwinfo` devices,
  info, client lists and channel survey, `luci-rpc` DHCP leases, the `dhcp`
  UCI config, the system `log`, the two conntrack counters under `/proc`, and
  running `/usr/sbin/nlbw` (nlbwmon's read-only traffic report, nothing else).
  Its only write permission is `/etc/init.d/nlbwmon restart`: no other action,
  on nlbwmon or any other service;
- adds an rpcd login `jarvis` with that ACL for read and write (write holds only
  that restart) and a new random password (hashed on the router with
  `uhttpd -m`), and reloads rpcd.

The password goes from the script into Identity through the internal API and
is never printed or saved anywhere else. Running the script again replaces it.
The login can also be entered by hand in Admin > Network > Router login; a
blank password there keeps the stored one.

The first connection pins the SHA-256 of the router's self-signed certificate.
A router presenting any other certificate never receives the password; saving
a different router address clears the pin.

To remove it: delete the ACL file and the `jarvis` login (`uci delete
rpcd.@login[N]; uci commit rpcd; /etc/init.d/rpcd reload`).

### Data use for wired devices

Counting every device's traffic, wired ones included, needs the router's
`nlbwmon` (`apk update && apk add nlbwmon luci-app-nlbwmon`). Its database
stays in `/var/lib/nlbwmon`, which on OpenWrt is RAM, so it does not wear
the flash; Jarvis keeps the history. Without it, data use falls back to the
access points' counters and covers Wi-Fi devices only (Admin > Network says
which).

nlbwmon can stall when it starts a new accounting period: it keeps running
but its table stays empty (in November 2026 it counted nothing from the 1st
until it was restarted on the 12th, and Jarvis recorded no data use). The
monitor treats an empty table as not working: it falls back to the access
points' counters, restarts nlbwmon (at most once an hour) and sends one
notice saying so, or how to allow the restart if the login may not.

### The router's log and each device's DNS lookups

The router forwards everything it logs to Jarvis as it happens (system, Wi-Fi,
firewall, DHCP, and every DNS lookup), so nothing is lost between polls of its
small log buffer. `services/control_plane/router_syslog.py` receives it on TCP
`ROUTER_SYSLOG_PORT` (5514; `0` turns it off), accepts lines only from the
router's address (from its login, or `ROUTER_SYSLOG_ALLOW`), and keeps, in
`data/network/router.db` for `ROUTER_LOG_RETENTION_DAYS` (30):

- **sites per device:** each lookup counted per hour, device (its MAC from the
  monitor's device list, so a new address is still the same device) and domain.
  Web traffic is encrypted, so domains are what can be seen, not pages;
- **the router log:** every other line, which Admin > Network's log shows once
  it arrives (before that, the polled buffer).

On the router (OpenWrt, nothing to install):

```
uci set dhcp.@dnsmasq[0].logqueries='1'
uci set dhcp.@dnsmasq[0].logdhcp='1'
uci set system.@system[0].log_ip='<server address>'
uci set system.@system[0].log_port='5514'
uci set system.@system[0].log_proto='tcp'
uci commit && /etc/init.d/dnsmasq restart && /etc/init.d/log restart
```

`data/network` must exist and belong to the stack's user (`PUID`) before the
control plane starts, or Docker creates it as root and nothing is kept (the
log says so). `GET /api/network/sites?hours=&device=` (admins only, through the
gateway) lists domains per device. A device using its own encrypted DNS
(Android Private DNS, iCloud Private Relay, a browser's secure DNS, a VPN) is
not seen; blocking those at the router is a separate decision.

## What is checked, every minute

- **Internet:** a TCP connection to 1.1.1.1, 9.9.9.9 or 208.67.222.222 on
  port 443 from the control plane. Down after two failed checks in a row.
  This runs even before a router is set up.
- **Router:** reachable or not (alert after three failed checks), restarts
  (its uptime went backwards).
- **Wi-Fi channel load:** from each radio's survey counters, the share of the
  last minute the channel was busy. Each client's share is estimated from the
  bytes it moved over its link rate, which is what makes a slow device that
  downloads nonstop stand out.
- **Reconnects:** `AP-STA-CONNECTED` lines in the router log, per device.
- **Capacity:** DHCP leases in each pool's range, the conntrack table, router
  memory.

## Alerts

Admins get these in the `admin` category, tagged `admin:network:<check>`. Each
is sent once when its condition starts and re-armed only when it has clearly
ended, so a problem that lasts is one notice.

| Alert | When | Re-armed |
|---|---|---|
| The internet is down / is back | 2 failed checks; "back" says for how long | at once |
| Jarvis can't reach the router / can reach it again | 3 failed checks | at once |
| The router restarted | uptime went backwards | every restart |
| \<device\> is crowding the \<band\> Wi-Fi | over 5 minutes, the channel at least 60% busy and the same device using at least 35% of the airtime | the channel under 40% busy for 5 minutes |
| \<band\> Wi-Fi is congested | 10 minutes at least 80% busy with no one device to blame | the channel calm again |
| \<device\> keeps dropping off Wi-Fi | 6 reconnects within 30 minutes | 24 hours later |
| Network nearly out of addresses | a DHCP pool 90% leased | under 80% |
| The router's connection table is nearly full | 85% of conntrack's maximum | under 70% |
| The router is low on memory | under 10% free | above 15% |

"The internet is down" may arrive late: phones away from home reach Jarvis
over the same connection.

## What is stored

In Redis, on the control plane:

- `network:status`: the latest picture (no credentials).
- `network:events`: the last 200 alerts.
- `network:log`: the router's log lines, the newest 25,000 (about a week),
  with the syslog level. The router keeps only 64 KB in memory and loses it on
  restart; this copy is what makes yesterday's problem visible today.
- `network:usage:<hour>`: each device's download and upload in that hour
  (`<mac>:down`, `<mac>:up`), for 35 days. From nlbwmon's per-device counters
  when installed (download is the device's rx), otherwise from the access
  points (download is the AP's tx). A counter that drops is treated as reset.
- `network:outages`: the last 500 internet outages, start and end.

## Admin > Network

- **Data use** for a day, week or month: the household's traffic as a chart
  (hourly up to two days, daily beyond, download and upload stacked), totals
  per local network, and each device's download and upload with its network.
- **Internet outages** in the last 30 days, with how long each lasted, and
  one still going on at the top.

Per-device data use shows what each family member's devices use, so Admin >
Network is for admins only.

## Devices

Jarvis keeps its own record for every device on the home network in the device
registry (``data/network/router.db``, ``devices`` table). An admin can give a
device an alias and details (kind, make, model, OS, owner, notes) in Admin >
Network; those hand-set values are never overwritten by detection.

### Registry ownership (canonical vs. derived)

- **Canonical device registry (identity):** ``services/control_plane/network_devices.py``
  (``data/network/router.db``, ``devices`` table). This is the single source of
  truth for a device's identity: MAC, alias, kind, make, model, OS, owner,
  notes, first/last seen, and detection source/provenance. The control plane
  API (``GET/PUT/DELETE /api/network/devices``, internal secret; proxied for
  admins by the gateway) reads/writes this record.
- **Derived notification/preference store:** HomeHub ``/hub/network_devices``
  (``services/homehub/registries.py``). This store holds per-device
  notification preferences and the owner's label: name, user, device type,
  arrival/departure push-notify flags, and arrival/departure email flags. It is
  keyed by MAC but is **not** a second identity registry; identity fields are
  owned by the canonical registry above. Adapters join the two by normalized
  MAC when a combined view is needed (``services/common/device_registry.py``).
- **Retired duplicate:** the old Redis ``device:registry:*`` copy used by the
  telemetry device tracker is retired. Redis keeps only operational presence
  state (``device:presence:*``, ``device:last_seen:*``, ``device:history:*``),
  which is a scoped cache/state, not a device registry.

Identification runs each monitor pass and fills in only what is missing:

- **MAC (OUI):** a locally administered (private) MAC is flagged and not
  guessed. Otherwise the OUI is looked up in the optional
  ``data/network/oui.csv`` (download with ``scripts/update_oui.sh``; a missing
  file disables the lookup). Common vendors map to a make.
- **User-Agent:** the gateway records the latest User-Agent per private LAN
  client IP in Redis (``network:ua``). The control plane maps IP to MAC with
  the current leases and parses the UA (iPad/iPhone/iPod, Android phone vs
  tablet from the ``Mobile`` token and the ``SM-...`` model code, Windows,
  Macintosh, ChromeOS, smart TVs, consoles). Safari on an iPad sends a Mac
  UA, so the Jarvis app sends ``X-Device-Hint: touch|no-touch`` and a Mac UA
  with touch is read as an iPad. A write happens only when an address shows a
  new UA or its last one is 5 minutes old; the check itself is in memory.
- **mDNS (Bonjour):** HomeHub (host network) hears what devices announce and
  serves it at ``GET /api/network/mdns``; the control plane reads it every
  minute (``HOMEHUB_URL``). Apple devices send their model id (``iPad13,4``,
  ``iPhone15,2``), Chromecasts their model, printers and Sonos theirs, with no
  app or login, so this identifies guests too. Only the segment HomeHub is on
  is heard unless the router reflects mDNS between VLANs.
- **DHCP fingerprint:** with dnsmasq's ``logdhcp`` on, each request's vendor
  class (``android-dhcp-14``, ``MSFT 5.0``, ``udhcp``) and requested option
  list are kept per MAC (``dhcp_fingerprint`` in ``router.db``) and name the
  OS family. Every device asks for an address, so this works for guests too.
- **DNS:** a device's lookups over the last 24 hours suggest make/OS (Apple,
  Android, Windows, Roku, Samsung TV, Amazon, Nintendo, PlayStation, Xbox).
- **Hostname:** names like ``iPad``, ``iPhone``, ``Galaxy-Tab``, ``DESKTOP-``,
  ``MacBook``, ``Chromecast``, ``Roku``, ``LGwebOSTV``, ``Samsung`` set
  kind/make.

``device_name`` resolves a device as alias, then ``<make> <model>``, then
``<kind> (<make>)``, then the router's static host name, then the DHCP
hostname, then the MAC. The alias is used everywhere the device is reported.

A MAC seen for the first time is added to the registry and admins are notified
once (``New device on the network``) with a link to Admin > Network and an
``Add details`` action. At most three such notices an hour are sent
individually; the rest are grouped into one (``and N more devices joined``).
Set ``NETWORK_NEW_DEVICE_NOTICE=0`` to turn the notice off.

API (admins only, proxied by the gateway): ``GET /api/network/devices``,
``PUT /api/network/devices/{mac}``, ``DELETE /api/network/devices/{mac}``.

### Device presence events (automation event bus)

``services/telemetry/device_tracker.py`` polls the control plane network
snapshot and emits device presence transitions on the Redis automation event
bus (stream ``automation:events``, configurable via
``AUTOMATION_EVENTS_STREAM``; the stream is capped at ``AUTOMATION_EVENTS_MAXLEN``
entries, default 2000). It is started by telemetry's main lifecycle.

Events:

- ``device_arrival`` — a MAC became present after being absent/unknown.
- ``device_departure`` — a previously present MAC has been absent longer than
  the debounce threshold (``DEVICE_AWAY_THRESHOLD_SECONDS``, default 300 s).

Schema (one JSON-encoded stream entry; values are stored as strings):

| Field | Meaning |
|---|---|
| ``event`` | ``device_arrival`` or ``device_departure`` |
| ``device_id`` | Normalized MAC (lower-case, colon-separated) |
| ``name`` | Alias/name label, or the MAC if unnamed |
| ``kind`` | Device kind/type when known, else null |
| ``owner`` | Owner/user id label when known, else null |
| ``at`` | UTC ISO-8601 timestamp |
| ``ts`` | Unix timestamp (seconds) |
| ``source`` | ``telemetry.device_tracker`` |
| ``transition`` | ``{"from":"away|home|unknown","to":"home|away"}`` |
| ``dedupe_key`` | ``<event>:<device_id>:<minute-bucket>`` for idempotent consumers |

Privacy/safety: the payload carries only the device id, label, kind, owner
label, timestamps, and transition metadata — no IP addresses, hostnames, SSIDs,
locations, browsing/DNS data, or other personal content. Dedupe/debounce
prevents repeated emissions for the same transition; operational presence state
is kept in scoped Redis keys (``device:presence:*``, ``device:last_seen:*``,
``device:history:*``), not as a device registry.

## Limits

- Devices behind the extender (192.0.2.230) are one Wi-Fi client of the
  router (its signal and airtime). Whether nlbwmon counts them one by one
  depends on the extender: a bridging one passes their own addresses through,
  one that translates them shows as a single device.
- Airtime shares are estimates from bytes and link rates; they are good at
  naming the device that dominates a channel, not exact.
