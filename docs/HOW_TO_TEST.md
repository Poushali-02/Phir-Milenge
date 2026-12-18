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
Once approved, AWS Step Functions starts the handover (`DemoMode="true"` = 30 s timers):

1. **Personal Telegram (Family):** Receives *"Rohan Das is waiting at desk desk-A. Go there and say this pickup code to the volunteer: XXXX"*.
2. **`Desk-A PHIR MILENGE` group:** Receives *"Handover PAIR-...: family is on the way"* with a **Confirm handover** button.
3. **Complete reunion:** Tap **Confirm handover** in `Desk-A PHIR MILENGE`, then reply in the group with the **4-digit pickup code**. The bot confirms `"Handover confirmed."` and marks the person **Reunited**.
   - *(Optional timeout test: If nobody confirms within **30 seconds**, `Desk-A` receives a reminder with a fresh code. After **60 seconds** total, `Control Room- PHIR MILENGE` receives an `ESCALATION` alert.)*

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
