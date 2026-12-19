# Skills and scripts

Everything in this repo is meant to be shared between houses. It covers common devices, plus rarer ones that more than one house has. Code for a device only one house has, and anything tied to one house (its addresses, tariff or routines), stays in that house's own install and is not committed here.

Device addresses come from environment variables, set in each house's `.claude/settings.local.json` under `"env"`. They have no defaults: a missing setting fails with a clear message instead of reaching another house's device.

| Variable | Used by |
|---|---|
| `VANTAGE_HOST` | `vantage_probe.py` (used by room-walk and room-edit), away-mode |
| `YAMAHA_HOST` | zone2-pandora |
| `SPA_HOST` | `spa-ws.py` |
| `UNIFI_HOST` | `unifi_probe.py` (local mode only; cloud mode needs a key, not a host) |
| `FG_SESSIONS_DIR` | room/app walk session state (default `.fg-sessions`) |
| `ICLOUD_MAIL_USER` | `icloud-mail.py` |

Skills and scripts that Instar itself installs (build, feedback, reflect and so on) are not part of this repo.

## Skills (`.claude/skills/`)

| Skill | What it does |
|---|---|
| align-rooms | Align room names across Home Assistant, HomeKit and FunkyGibbon: show mismatches, pick the canonical system, apply renames, create missing rooms. |
| app-walk | Catalog the devices, routines and screens of a phone/web app (Alexa, Tuya, Hayward Omni, HomeKit…) from conversation and screenshots, into FunkyGibbon. |
| away-mode | Turn house Away Mode on or off: Alexa routines, water-heater vacation mode, departure/return checklists. |
| imessage-doctor | Diagnose iMessage not receiving or not sending on a macOS Instar agent: stale chat.db hardlink/WAL, deadlocked IMDPersistenceAgent, lost tmux Automation permission. |
| morning-weather | Today's weather from Tempest and Ambient Weather, sent by iMessage. |
| room-edit | Edit a catalogued room: rename, aliases, move devices, mark inoperable, remove dead entries. Review before commit. |
| room-walk | Stand in a room and catalog it by conversation and photos (devices, keypads, doors, non-networked items), with Vantage load probing. Review before commit. |
| shortcut-library | Manage the house's iOS Shortcuts library and onboarding packages. |
| storm-watch | During a Red Flag Warning: hourly Tempest lightning, PurpleAir PM2.5 and nearby CAL FIRE checks; alerts on concerning change; stops when the warning lifts. |
| vehicle-walk | Stand by a car, EV, bike or restoration and talk; photos and transcript become dated events, parts and locations on the vehicle's record in FunkyGibbon. |
| zone2-pandora | Yamaha receiver zone 2: turn on and pick a Pandora station by name. |

## Scripts (`.claude/scripts/`)

### FunkyGibbon (house knowledge graph)
| Script | What it does |
|---|---|
| `fg_client.py` | FunkyGibbon client over the MCP tools (the REST API was removed in v0.7.0). |
| `fg_client_selftest.py` | Live checks for `fg_client.py`. |
| `room_session.py`, `room_commit.py` | Room-walk/room-edit session state, and applying a reviewed session to the graph (including photos on new doors and photos no diff referenced, which attach to the room). |
| `app_session.py`, `app_commit.py` | The same for app-walk. |
| `vehicle_commit.py` | Apply a vehicle-walk session to a FunkyGibbon vehicles server. |
| `render_review.py` | Render a session draft as markdown for review. |
| `image_compress.py` | Shrink photos before upload. On macOS, falls back to `sips` when Pillow is missing or can't read the file (e.g. HEIC). |
| `backup-funkygibbon.py` | Back up the graph only when it has changed. |
| `fg-upgrade-verify.sh` | Checks to run after upgrading the-goodies (FunkyGibbon/KittenKong). |
| `fg-rotate-admin-password.sh` | Rotate the FunkyGibbon admin password. |

### Devices
| Script | What it does |
|---|---|
| `vantage_probe.py`, `vantage_dc_parser.py` | Vantage InFusion lighting: live controller helper, and parser for a VDC `.dc` project export. |
| `homekit-dump.py` | Dump HomeKit accessories from the macOS HomeKit database. |
| `alexa-auth.js`, `alexa-probe.js` | One-time Alexa sign-in, then query devices, rooms and state. |
| `ecobee-api.py` | Ecobee cloud API: thermostats and sensors. |
| `wine-cabinet-monitor.py` | Wine cabinet temperatures via ecobee sensors. |
| `unifi_probe.py` | UniFi clients and devices, via the local Network API or the cloud Site Manager API. |
| `spa-ws.py` | Arctic Spa local control for controller firmware 3.x (WebSocket, stdlib only). |

### Weather and safety
| Script | What it does |
|---|---|
| `ambient-weather.mjs` | Current Ambient Weather readings. |
| `weather_devices.py` | Read access for the weather/air-quality devices (Tempest, Ambient, PurpleAir). |
| `calfire-nearby.py` | Active CAL FIRE incidents near the house, by distance. |
| `storm-watch-gate.sh` | Lets the storm-watch job skip once the watch has ended. |

### iMessage and agent health
| Script | What it does |
|---|---|
| `imessage-db-mirror.sh` | Publish a consistent copy of the Messages database every few seconds for the adapter to poll. The lasting fix for an agent that stops hearing messages because its chat.db hardlink went stale. It only takes effect once the house's iMessage adapter `dbPath` points at `.instar/imessage/chat-mirror.db` instead of the old hardlink. |
| `imessage-relink-chatdb.sh` | Re-make the chat.db hardlink (the lighter-weight alternative to the mirror). |
| `restart-attachments-watcher.sh` | Restart the iMessage attachments watcher to refresh its file-system event stream. |
| `imessage-send-photo.sh` | Send an image by iMessage. |
| `outbound-channel-check.py` | Probe every channel the agent uses to reach its owner. |
| `scheduler-health-check.py` | Find scheduled jobs that are silently stuck. |
| `icloud-state-backup.sh` | Nightly backup of the agent's local config and state to iCloud Drive. |
| `icloud-mail.py` | Read-only access to the house agent's own iCloud inbox. |
