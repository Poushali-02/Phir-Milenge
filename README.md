# Phir Milenge

Family reunification for Gangasagar Mela (Winter Hacks 2026, Team Nano Pineapple).
Live app: https://phir-milenge.amplify.app
Repo: https://github.com/Poushali-02/Phir-Milenge
Works alongside the government's `e-Parichay` bands; it doesn't replace them.

**Code decides, models only assist.** Rekognition, Transcribe and (optional, off) Bedrock
only *propose* candidate pairs. Cedar policies and deterministic code decide access,
consent, two-person approval for minors, repeat-voting and deletion.

## Architecture

<img width="1344" height="756" alt="image" src="https://github.com/user-attachments/assets/3e017e6f-0d92-4e30-b1d5-7d9c49916fed" />


Everything is serverless and runs in one region, **ap-south-1 (Mumbai)**, defined in one
SAM template (`template.yaml`).

- **Who uses it.** Volunteers (desk, field, control room), families and the public use the
  PWA on **Amplify Hosting**. Families and desks also get messages through the **Telegram bot**,
  which calls back into the API through a webhook.
- **Sign-in and API.** **Cognito** signs volunteers in (user pool with desk, field and admin
  groups) and gives the browser short-lived credentials (identity pool) for live Transcribe
  streaming only. **API Gateway** has an HTTP API with a Cognito JWT authorizer and a
  WebSocket API for live updates. Public pages (`/exit`, `/board`, family status) need no login.
- **Compute.** **Lambda** functions (Python 3.12, arm64) do the work: intake and matching,
  active search and the exit map (Dijkstra routes), verification and handover, the public and
  admin API, and the daily purge. Every request is checked by **Cedar** policies inside the
  function before anything is read or changed.
- **Orchestration.** **SQS** (with a dead-letter queue) feeds the found-person worker that runs
  matching. **Step Functions** runs two state machines: the handover (pickup code, reminder,
  escalation to the control room) and the search alert (widening from the tower to nearby
  towers to the whole mela). **EventBridge** triggers the worker when a Transcribe job finishes
  and runs the daily purge.
- **AI services, proposing only.** **Rekognition** keeps two face collections (missing and
  found) and suggests possible matches. **Transcribe** turns voice notes and loudspeaker
  announcements (bn-IN, hi-IN, en-IN) into text. A human approves every match; nothing is
  decided by a model.
- **Data.** **DynamoDB** holds everything in one table (2 GSIs, TTL for automatic expiry,
  Streams for the purge). Photos and consent clips sit in **S3**, encrypted with a
  customer-managed **KMS** key.
- **Watching it.** **CloudWatch** alarms and **SNS** alert the team to errors and stuck
  handovers; **AWS Budgets** warns before costs grow.

## Layout

| Path | What |
|---|---|
| `policies/` | Cedar schema + rules (canonical). `scripts/sync_policies.py` copies them into `backend/policies/` for Lambda |
| `backend/shared/` | `db.py` single-table DynamoDB, `authz.py` Cedar, `audit.py` hash chain, `matcher.py` rapidfuzz districts + Devanagari/Bengali transliteration, loudspeaker 90 s repeat voting, `pickup.py` HMAC pickup codes |
| `backend/handlers/` | One Lambda per file (routes listed in each docstring) |
| `backend/statemachines/handover.asl.json` | Task-token handover: notify → remind → escalate, capped retries |
| `backend/statemachines/search_alert.asl.json` | Search-alert loop: tick → wait, until reunited or timed out |
| `backend/shared/search.py`, `backend/data/zones.json` | Active search: duty check-in, widening alerts, hotspot jobs. `zones.json` is a **demo layout**: replace it with the real towers and hotspots |
| `backend/data/districts_in.json` | WB 23, Jharkhand 24, Odisha 30, Bihar 38, UP 75 districts + aliases |
| `template.yaml` | AWS SAM: everything, new-account safe |
| `frontend/` | React + Vite + TS PWA: volunteer screens, family status link, public board |
| `tests/` | `pytest` (moto for AWS); `load_smoke_test.py` runs against a deployed stack |

## Run the tests

```powershell
python -m venv .venv; .\.venv\Scripts\pip install -r requirements-dev.txt; .\.venv\Scripts\python -m pytest
```

## Try the screens without AWS

```powershell
cd frontend; npm install; npm run dev:mock
```

Open http://localhost:5173 and pick a volunteer. Mock mode keeps all data in this
browser's localStorage and applies the same rules as the backend (desk isolation,
two approvals for a minor, pickup code with 3 tries, loudspeaker repeat voting).
The demo family is `CLUSTER-905`; its status page is `/status/905a905a905a905a905a905a`
and Munni's band code is `QR-11111111-2222-4333-8444-555555555555`.
"Reset demo data" on the sign-in screen starts over.

| Screen | Who | Path |
|---|---|---|
| Family intake (ticket, QR bands, consent then photo) | desk | `/intake` |
| Verification queue (side by side, approve/reject, pickup code) | desk | `/queue` |
| Active searches (check in, missing people near you, hotspot checks, "Found them") | field, desk | `/search` |
| Search status (how each search is going, who is on duty where) | desk, admin | `/control` |
| Scan band (camera or typed code) | field, desk | `/scan` |
| Found person (consent clip, photo, voice note) | field, desk | `/found` |
| Tower listener (live Transcribe streaming of loudspeaker announcements in Bengali, Hindi or English) | field, desk | Tower listener tab |
| Privacy & audit (live Cedar deny test, retention, hash chain) | desk, admin | `/privacy` |
| Family status link (no login) | family | `/status/<token>` |
| Public counts | anyone | `/board` |
| Nearest exit gate (no login) | anyone | `/exit` |
| Map: volunteers on duty, searches, gates, desks | field, desk, admin | `/map` |

### Active search and hotspots

Before this, volunteers only reacted: someone had to bring the lost person to a desk.
Now a missing report starts a search.

1. **Duty check-in.** A volunteer picks the zone or hotspot they are at (`/search`). It lasts
   12 hours. Only checked-in volunteers see alerts, and only for zones the alert has reached
   (Cedar `view-search-alert-in-duty-zone`).
2. **Alert.** Intake asks where and how long ago the person was last seen. The alert goes to
   that zone, then neighbouring zones after 10 min, then every zone and the control room after
   30 min. Children under 14, people 60+ and unknown ages widen twice as fast.
3. **Escalate early.** If nobody taps "I'm searching" for 5 min after a widening, it widens
   now. At "every zone" with still nobody searching, the control room is told once.
4. **Hotspots.** Ghat steps, bus stand, a big shop and similar places each become a job,
   offered to one volunteer at a time: at the hotspot, then in its zone, then next door. No
   answer in 2 min moves it on. Nobody free means it is marked uncovered and the control room
   is asked to send someone or phone the post.
5. **Found them** pre-fills the found-person form. The desk still verifies (two volunteers for
   a minor) and the pickup code still decides the handover.

Privacy: Telegram zone groups (`ZoneChatIds`) get a description only, never a name or photo.
The photo is shown in the app only if the family agreed at intake, only to a volunteer who
tapped "I'm searching", as a 2-minute link. The alert disappears the moment a match is being
checked, and comes back if the desk says "Not the same". After 6 hours the automatic search
stops and the control room is asked to follow up with police.

**Escalated handover.** If the family doesn't come in time or three wrong codes are typed, the
pair now stays on the desk as "Handover escalated" with **Send a new pickup code** (two
volunteers for a minor). Before this it was a dead end.

### Map and exit gates

"Which exit gate do I use?" is a constant question at the mela. The organisers pick the gate:
each zone in `backend/data/zones.json` has the gate they want people to use and a hint
("head for the bus stand"). The **way there** is a real walking route: Dijkstra's shortest
path over the walkway network in `backend/data/walkways.json` (`backend/shared/routes.py`;
the same code in TypeScript runs mock mode). Walk times come from route length at a slow
crowd pace (50 m/min), and the route is drawn on the map as a blue line along the lanes.

The walkway network in the repo is **dummy data**: real streets around Gangasagar from
OpenStreetMap (© OpenStreetMap contributors, ODbL 1.0), with demo towers and gates snapped
onto them. Before a pilot, replace it with the organisers' walkways (barricaded lanes,
one-way paths: an edge `[a, b, 1]` is walkable from a to b only), then run
`python scripts/sync_policies.py`.

- **`/exit`** (public, no login): tap your tower, or "Use my location". The phone works out
  the nearest tower itself; the location is never sent or stored. The last answer is kept on
  the phone for when the network drops.
- **Gate switch** (control room, Cedar `set-gate-status-control-room`, admin only): mark a
  gate open, crowded or closed on `/map`. A closed gate sends people to the quickest open
  gate by walking route; a crowded one keeps the assignment and offers an alternative.
  Every change is in the audit log.
- **Crossing switch** (same Cedar right, `POST /checkpoints/{id}`): block a crossing on
  `/map` (crush, barricade) and every route goes round it ("🚧 Bus road crossing is blocked,
  so this route goes round it"). If no way to the gate is left, people are sent to the next
  reachable gate. Blocked crossings show on the public map; changes are audited and posted
  to the updates channel with the towers affected.
- **Open in Google Maps** on `/exit`: a walking-directions link to the gate, for people who
  prefer it. The page says plainly that Google Maps doesn't know mela barricades or blocked
  crossings, and the blue line does.
- **Telegram `/map`** (anyone, also `/exit`, `/start`): tower buttons, a button that opens
  `/exit`, or share a location in a private chat. The location is used once to pick the
  tower and is not stored or logged. The answer gives the walk time and the landmarks on the
  way ("Via: Bus road crossing"), then the gate as a **map pin** (Telegram `sendVenue`) that
  opens in the phone's maps app.
- **Live gate updates channel** (optional, `GateChannelId`): every gate or crossing change is posted to a
  public Telegram channel ("⛔ Gate 2 closed. Tower 3 → use Gate 1…"). Anyone can join it; the
  bot stores nothing about who reads it. `/exit` and the bot's `/map` menu link to it. Posts
  only when the status actually changes.
- **Staff `/map`**: how many volunteers are checked in at each zone and hotspot (from duty
  check-in, never GPS), which zones an open search reaches (counts only, no names), gates
  and help desks. Tap a tower or hotspot: **Open alert** for searches you can see there
  (jumps to the alert on Active searches), and **Check in here** to move your duty there.
- **📍 locate button** on both maps: a blue dot for where you are, following you as you walk.
  It uses the phone's GPS only after the button is tapped, and the position stays on the
  phone. Nothing is sent or stored.

The `/exit` page and staff map check for changes every 30 s and 15 s while open. The bot
replies only when asked; push news goes through the channel.

The map is [mapcn](https://mapcn.dev) (MIT, MapLibre GL) in
`frontend/src/components/ui/map.tsx`. The basemap is CARTO's free tiles by default
(© OpenStreetMap contributors, © CARTO). With `VITE_MAP_API_KEY` set it uses Amazon Location
instead (see AWS setup). Temporary mela gates, towers and desks are not on any basemap, so
they always come from our own layout. "Simple (offline)" draws the layout without tiles, and
is used automatically when the phone is offline or the basemap fails.

The positions in `zones.json` are **dummy** points near the south of Sagar Island. Replace
them with the organisers' real gates, towers and walk times before a pilot.

GPS tracking of volunteers stays out of scope (privacy, battery, patchy network at the mela).

### Languages

The tower listener streams in **Bengali (`bn-IN`)**, Hindi (`hi-IN`) or English (`en-IN`); the volunteer
picks the tower's language on the phone (default Bengali). AWS lists `bn-IN` as
streaming-capable except in af-south-1, ap-northeast-1, ap-southeast-5, ap-southeast-7
and cn-northwest-1, so Mumbai (`ap-south-1`) works
([supported languages](https://docs.aws.amazon.com/transcribe/latest/dg/supported-languages.html)).
The parser reads Bengali and Devanagari script and Bengali digits (৩ → 3), so district,
name, age and camp come through the same repeat-voting either way. The custom vocabulary
(`phir-hi`) is Hindi-only for now; Bengali runs without one. Voice notes from found
people use batch Transcribe in the language set by `VoiceNoteLanguage` (`hi-IN`, `en-IN` or `bn-IN`).

## Deploy

See [docs/AWS_SETUP.md](docs/AWS_SETUP.md). Nothing deploys without you running `sam deploy`.

## DynamoDB access patterns

| Need | Key |
|---|---|
| Family + all members | `PK=CLUSTER#<id>` (query) |
| Band scan → person | GSI `QrTokenIndex` on `qr_token` (sparse, opaque `QR-<uuid>`) |
| Every missing person (tower listener, matching) | GSI `StatusIndex`, `gsi1pk=STATUS#missing` |
| A desk's verification queue | GSI `StatusIndex`, `gsi1pk=QUEUE#<desk>` |
| Stop duplicate tickets | `ANCHOR#<sha256(phone)>` conditional put |
| Family status link | `STATUSLINK#<token>` |
| Audit chain | `AUDIT#main`, `SK=SEQ#<n>` |
| Who is on duty in a zone | GSI `StatusIndex`, `gsi1pk=DUTYZONE#<zone>` (item `DUTY#<vol>`, 12 h) |
| Alerts reaching my zone | GSI `StatusIndex`, `gsi1pk=ALERTZONE#<zone>` and `ALERTZONE#ALL`, urgent first |
| Hotspot jobs offered to me | GSI `StatusIndex`, `gsi1pk=JOBFOR#<vol>` (sparse) |
| A desk's open alerts | GSI `StatusIndex`, `gsi1pk=ALERTS#open`, `gsi1sk` begins with `<desk>#` |

Cluster status is derived from member statuses: `REGISTERED`, `OPEN`,
`PARTIALLY_RESOLVED`, `RESOLVED`. Alerts stay on until `RESOLVED`.
