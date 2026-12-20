# How to Test Phir Milenge (Live AWS & Local Mock)

This guide walks teammates through testing the end-to-end reunification flow, two-person minor approval, and Telegram handover notifications.

---

## Option A: Test on Live AWS (`https://phir-milenge.amplify.app`)

### 1. Browser Setup (2 Separate Sessions)
> **Important:** Do **not** open both logins as two tabs in the same Incognito window—they share `localStorage` and will overwrite each other's Cognito session.

- **Window 1 (Normal browser):** Open `https://phir-milenge.amplify.app` and sign in as **`rehodra14+desk1@gmail.com`** (`desk` at `desk-A`).
- **Window 2 (Incognito window):** Open `https://phir-milenge.amplify.app` and sign in as **`rehodra14+desk2@gmail.com`** (`desk` at `desk-A`).

*(Ask the repo owner for the Cognito passwords or temporary passwords.)*

---

### 2. Window 1 (`desk1`) — Family Intake (`/intake`)
1. Select **Someone is lost now**.
2. Fill in the **Anchor contact**: `9830012345`
3. Fill in **Member 1** (the missing person):
   - **Name or description:** `Rohan Das`
   - **Age:** `16` *(use `< 18` to test the 2-person minor approval rule between `desk1` and `desk2`; use `22` for 1-click approval)*
   - **Gender:** `M`
   - **District:** `Paschim Medinipur`
   - **Identifying marks / clothes:** `blue shirt, glasses`
   - Check **Missing now** (and optionally **Give a QR band** if testing QR scan).
4. Submit the form.
5. **Consent & Photo:**
   - Record the **spoken consent** clip.
   - Click **Take photo** or **Upload photo** and provide a clear face photo (this indexes the face in Rekognition).
6. **Link Family Telegram:**
   - Open the `t.me/phir_milenge_bot?start=...` link (or scan the Telegram QR) on your phone and tap **Start** in Telegram.
   - This binds your personal Telegram chat to receive family alerts and the 4-digit pickup code.

---

### 3. Window 2 (`desk2`) — Found Person (`/found`)
1. Go to **Found person** (`/found`).
2. Record **spoken consent** and upload/take a photo of the **same person** (from Step 2).
3. Fill in details:
   - **Name or description:** `Rohan`
   - **Age:** `16`
   - **District:** `Paschim Medinipur`
   - **Identifying marks / clothes:** `blue shirt`
4. Submit and wait **5–10 seconds** for the SQS worker and Rekognition `SearchFacesByImage` to match the two photos.

---

### 4. Verify & Two-Person Approval (`/queue`)
1. In **Window 1 (`desk1`)**, open **Verify** (`/queue`).
   - You should see the candidate pair side-by-side with the Rekognition similarity score.
   - Click **Approve** (1/2 approvals recorded).
2. Because `Age = 16` (`< 18`), handover will **not** start until a second volunteer approves:
   - Switch to **Window 2 (`desk2`)** → open **Verify** (`/queue`) → click **Approve**.

---

### 5. Telegram Handover & Escalation Check
Once approved, AWS Step Functions starts the handover (`DemoMode="true"` = 5 min timers):

1. **Personal Telegram (Family):** Receives *"Rohan Das is waiting at desk desk-A. Go there and say this pickup code to the volunteer: XXXX"*.
2. **`Desk-A PHIR MILENGE` group:** Receives *"Handover PAIR-...: family is on the way"* with a **Confirm handover** button.
3. **Complete reunion:** Tap **Confirm handover** in `Desk-A PHIR MILENGE`, then reply in the group with the **4-digit pickup code**. The bot confirms `"Handover confirmed."` and marks the person **Reunited**.
   - *(Optional timeout test: If nobody confirms within **5 minutes**, `Desk-A` receives a reminder with a fresh code. After **10 minutes** total, `Control Room- PHIR MILENGE` receives an `ESCALATION` alert and the pair shows as **Handover escalated** in Verify. Tap **Send a new pickup code** (both desk volunteers for a minor) to start again.)*

---

### 6. Active search (needs this branch deployed)
1. Sign in as a **field** volunteer on a phone → **Active searches** → check in at *Bus stand*.
2. As `desk1`, create a family with a missing member: **Last seen near** = *Tower 4*, 10 min ago, tick the photo-sharing box.
3. Within 15 s the phone shows the person and a **Check Bus stand** job. Tap **I'll go**, then **I'm searching**, then **Show photo**.
4. `desk1` → **Search status** shows the alert, 1 searching, and which hotspots nobody covers.
5. Phone → **Found them** → record consent → **Send for matching**. The pair appears in `desk1`'s Verify queue with source `search_alert`; the alert disappears from the phone.
6. Leave a second alert with nobody searching: after about 1 min it widens to Towers 3 and 5, then to every zone and the control-room group.

### 7. Map and exit gates (needs this branch deployed)
1. Open `/exit` on a phone with no login → tap **Tower 4** → "Go to Gate 2 (bus road), 19 min walk", "Via: Bus road crossing", and a blue route on the map. **Open in Google Maps** opens walking directions to the gate.
2. Sign in as the **admin** → **Map** → under **Exit gates** tap **closed** for Gate 2.
3. Back on `/exit` (refreshes every 30 s, or reload) → Tower 4 now says Gate 2 is closed, walk to Gate 3.
4. Telegram: send `/map` to the bot from any account → tap **Tower 4** → same answer, then a map pin for the gate. Or share a location (📎 → Location): the bot replies with the nearest tower's gate.
5. As a field volunteer, check in at *Bus stand* → **Map** shows 1 on duty there, ringed.
6. If `GateChannelId` is set: steps 2 and 6 each post one message to the channel (no repeat if you tap the same status twice).
7. As the field volunteer, tap **Tower 4** on the map → **Open alert** jumps to the search; **Check in here** on another tower moves your duty.
8. On a phone, tap 📍 on the map: a blue dot shows where you are and follows you.
9. As the admin, under **Crossings** tap **blocked** for *Bus road crossing*. On `/exit`, Tower 4 now says 31 min with "🚧 Bus road crossing is blocked, so this route goes round it", and the blue line goes round the red marker. Tower 1 is unchanged (22 min).
10. Set Gate 2 back to **open** and the crossing back to **open** when done.

### 8. Full story test: every feature in one run

One scenario, tested start to finish. **Rohan, 16, gets separated from his mother near Tower 4.**
Volunteers search, find him and hand him back; then the family needs a way out while a gate is
shut and a crossing is jammed.

**Stage 1: automated checks (2 min).** From the repo root: `python -m pytest -q`. Every test
should pass. These check the rules (matching, approvals, pickup codes, search widening, gates,
routes, Cedar permissions) without any screens.

**Stage 2: rehearsal in mock mode (laptop, no AWS).** Run `npm run dev:mock` in `frontend`.
Use **tabs in one Chrome window**: in mock mode tabs share the same data, but different
browsers (Chrome and Brave) don't. Telegram steps can't be tried here.

| Tab | Sign in as | Plays |
|---|---|---|
| 1 | Alice (desk, Desk A) | desk volunteer who takes the report |
| 2 | Arjun (desk, Desk A) | second approver (Rohan is a minor) |
| 3 | Fiona (field) | volunteer walking the grounds |
| 4 | Ravi (admin) | control room |
| 5 | no login, `/exit` | a pilgrim looking for the exit |

**Stage 3: the real run on the live site.** Each login needs its own browser session:

| Where | Who |
|---|---|
| Chrome, normal window | desk1 |
| Chrome, Incognito window | desk2 |
| Edge (or another browser) | admin (control room) |
| Phone browser | field volunteer |
| Phone Telegram | the mother, and later any pilgrim |

**The story (same order in Stage 2 and Stage 3):**

| # | Who | Do | Check |
|---|---|---|---|
| 1 | desk1 | Intake → *Someone is lost now* → Rohan, 16, last seen near **Tower 4**, tick photo sharing → consent and photo → mother taps the Telegram link | Family is linked in Telegram |
| 2 | field (checked in at *Bus stand*) | A job appears within 15 s → **I'll go** → **I'm searching** → **Show photo** | desk1's **Search status** shows 1 searching |
| 3 | field | **Map** → tap **Tower 4** → **Open alert** | Jumps to Rohan's card; 📍 shows your blue dot |
| 4 | admin | **Map** → close **Gate 2** → block **Bus road crossing** | Channel gets two posts (if `GateChannelId` is set) |
| 5 | pilgrim (no login) | `/exit` → **Tower 4**; Telegram `/map` → **Tower 4** | Gate 2 closed, walk to Gate 3; blue line goes round the blocked crossing; Telegram sends the same answer plus a map pin |
| 6 | field | **Found them** → consent and photo → **Send for matching** | The pair appears in Verify |
| 7 | desk1, then desk2 | **Verify** → **Approve** (two approvals: he's a minor) | Handover starts |
| 8 | mother, Desk A group | Mother gets a 4-digit code → **Confirm handover** → type the code | "Handover confirmed"; Rohan shows as Reunited |
| 9 | family (phone) | `/exit` → their tower → follow the blue line, or **Open in Google Maps** | Walking directions to the gate open |
| 10 | admin | Set Gate 2 and the crossing back to **open** | Tower 4 → Gate 2, 19 min again |

**Optional "what if" checks:** leave a second report with nobody searching (after about a
minute it widens to nearby towers, then everywhere); don't confirm a handover (a new code
after 5 min, a control-room escalation after 10 min).

**Passed when:** Rohan ends up Reunited, every check above happened, and no public screen
(`/exit`, `/board`, the map) showed a name or photo.

---

## Option B: Test Offline in Local Mock Mode (No AWS Needed)
```powershell
cd frontend
npm install
npm run dev:mock
```
Open `http://localhost:5173`.
- **Pre-seeded family:** `CLUSTER-905`
- **Status page:** `http://localhost:5173/status/905a905a905a905a905a905a`
- **Demo QR band code:** `QR-11111111-2222-4333-8444-555555555555`
- Use **Reset demo data** on the sign-in screen to reset `localStorage`.
- Public exit page: `http://localhost:5173/exit`. Sign in as **Ravi** → **Map** to open or close gates; Telegram `/map` needs the deployed bot.
