# Phir Milenge + Ishaara

Family reunification for Gangasagar Mela (Winter Hacks 2026, Team Nano Pineapple).
Repo: https://github.com/Poushali-02/Phir-Milenge
Works alongside the government's `e-Parichay` bands; it doesn't replace them.

**Code decides, models only assist.** Rekognition, Transcribe and (optional, off) Bedrock
only *propose* candidate pairs. Cedar policies and deterministic code decide access,
consent, two-person approval for minors, repeat-voting and deletion.

## Layout

| Path | What |
|---|---|
| `policies/` | Cedar schema + rules (canonical). `scripts/sync_policies.py` copies them into `backend/policies/` for Lambda |
| `backend/shared/` | `db.py` single-table DynamoDB, `authz.py` Cedar, `audit.py` hash chain, `matcher.py` rapidfuzz districts + Devanagari/Bengali transliteration, `ishaara.py` 90 s repeat voting, `pickup.py` HMAC pickup codes |
| `backend/handlers/` | One Lambda per file (routes listed in each docstring) |
| `backend/statemachines/handover.asl.json` | Task-token handover: notify → remind → escalate, capped retries |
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
two approvals for a minor, pickup code with 3 tries, Ishaara repeat voting).
The demo family is `CLUSTER-905`; its status page is `/status/905a905a905a905a905a905a`
and Munni's band code is `QR-11111111-2222-4333-8444-555555555555`.
"Reset demo data" on the sign-in screen starts over.

| Screen | Who | Path |
|---|---|---|
| Family intake (ticket, QR bands, consent then photo) | desk | `/intake` |
| Verification queue (side by side, approve/reject, pickup code) | desk | `/queue` |
| Scan band (camera or typed code) | field, desk | `/scan` |
| Found person (consent clip, photo, voice note) | field, desk | `/found` |
| Ishaara tower listener (live Transcribe streaming in Bengali, Hindi or English) | field, desk | `/ishaara` |
| Privacy & audit (live Cedar deny test, retention, hash chain) | desk, admin | `/privacy` |
| Family status link (no login) | family | `/status/<token>` |
| Public counts | anyone | `/board` |

### Languages

Ishaara streams in **Bengali (`bn-IN`)**, Hindi (`hi-IN`) or English (`en-IN`); the volunteer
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
| Every missing person (Ishaara, matching) | GSI `StatusIndex`, `gsi1pk=STATUS#missing` |
| A desk's verification queue | GSI `StatusIndex`, `gsi1pk=QUEUE#<desk>` |
| Stop duplicate tickets | `ANCHOR#<sha256(phone)>` conditional put |
| Family status link | `STATUSLINK#<token>` |
| Audit chain | `AUDIT#main`, `SK=SEQ#<n>` |

Cluster status is derived from member statuses: `REGISTERED`, `OPEN`,
`PARTIALLY_RESOLVED`, `RESOLVED`. Alerts stay on until `RESOLVED`.
