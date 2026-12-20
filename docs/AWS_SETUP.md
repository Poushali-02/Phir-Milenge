# AWS setup, end to end (Windows / PowerShell)

Everything here is done **by you**, in your terminal or the AWS console. Steps that
create billable resources are marked **(creates resources)**. Nothing in this repo
has touched AWS yet.

Region used throughout: `ap-south-1` (Mumbai). Profile name: `phir`.

---

## 0. Before you start: cost and limits

| Service | What we use | Free tier / cost notes |
|---|---|---|
| Lambda (arm64) | 13 functions | 1M requests + 400k GB-s/month always free |
| API Gateway HTTP + WebSocket | REST + family buzz | 12-month free tier: 1M HTTP calls, 1M WS messages + 750k connection-minutes |
| DynamoDB on-demand | 1 table, 2 GSIs, TTL, stream | 25 GB storage free; on-demand requests are cheap at demo volume |
| S3 + KMS | 1 bucket, 1 customer-managed key | **KMS key costs about $1/month** (prorated); deleting the stack schedules it for deletion after 7 days |
| Rekognition | 2 collections, IndexFaces, SearchFacesByImage | 12-month free tier for new accounts covers demo volume |
| Transcribe | batch voice notes + streaming | 12-month free tier: 60 min/month |
| Step Functions (Standard) | handover | 4,000 state transitions/month free |
| Cognito | user pool + identity pool | free at this size |
| Amplify Hosting | PWA | 12-month free tier for build minutes/hosting |

Check the free-tier terms on your own account's Billing page: they changed for
accounts created after July 2025 (credit-based), so look before you assume.

New accounts often have a **Lambda concurrency limit of 10**. The template never
sets reserved concurrency and caps the SQS worker at 2, so it deploys under that.

---

## 1. Account safety (console, 10 min)

1. Sign in as root once, turn on **MFA for root** (IAM → Security credentials).
2. **IAM Identity Center** → Enable → create a user for yourself (and one per
   teammate) → give them the `AdministratorAccess` permission set for this account.
   Write down the **AWS access portal URL** it shows.
3. Billing → **Budgets** → create a $10 monthly cost budget with an email alert.
   (The stack also creates one if you pass `AlertEmail`, but have one before deploying.)

From here on, never use root.

---

## 2. Install the tools (terminal)

```powershell
winget install --id Amazon.AWSCLI -e
```
```powershell
winget install --id Amazon.SAM-CLI -e
```

Close and reopen the terminal, then check:

```powershell
aws --version; sam --version
```

Docker is already installed on this machine; it's only needed if you want
`sam build --use-container`. The plain `sam build` works because the
dependencies are pinned to versions that ship arm64 wheels.

---

## 3. Log the CLI in (terminal, you type everything)

```powershell
aws configure sso --profile phir
```

It asks for the access portal URL from step 1.2 and region `ap-south-1`, then opens
a browser to approve. Check it worked:

```powershell
aws sts get-caller-identity --profile phir
```

Later sessions: `aws sso login --profile phir`.

Optional: see your Lambda concurrency limit (`L-B99A9384` = "Concurrent executions"):

```powershell
aws service-quotas get-service-quota --service-code lambda --quota-code L-B99A9384 --profile phir --region ap-south-1
```

---

## 4. Telegram bot (phone, 5 min)

1. In Telegram, open **@BotFather** → `/newbot` → pick a name and a username ending in `bot`.
   Keep the **token** private (it goes only into the deploy command).
2. Create a Telegram group per desk (e.g. "Desk A – Phir Milenge"), add the bot.
   Send any message in the group, then get the group's chat id:

```powershell
$env:TG_TOKEN = Read-Host "Bot token"
```
```powershell
(Invoke-RestMethod "https://api.telegram.org/bot$($env:TG_TOKEN)/getUpdates").result | ForEach-Object { $_.message.chat } | Select-Object id, title -Unique
```

   Group ids are negative numbers like `-1001234567890`. Do the same for a
   **control room** group (escalations go there).

---

## 5. Generate two secrets (terminal)

```powershell
python -c "import secrets; print('PEPPER', secrets.token_urlsafe(32)); print('WEBHOOK', secrets.token_urlsafe(32))"
```

Keep both in your password manager. The pepper hashes pickup codes; the webhook
secret proves requests to `/telegram/webhook` really come from Telegram.

---

## 6. Build locally (no AWS changes)

From the repo root:

```powershell
python scripts/sync_policies.py
```
```powershell
sam validate --lint --profile phir --region ap-south-1
```
```powershell
sam build
```

`sync_policies.py` copies `policies/` into `backend/policies/` so Lambda bundles the
same Cedar files the tests ran against (a test fails if they drift).

---

## 7. Deploy **(creates resources)**

Fill in your values, then run it. `confirm_changeset = true` in `samconfig.toml`
makes SAM show every resource and wait for your `y`.

```powershell
sam deploy --profile phir --parameter-overrides `
  PickupCodePepper="<PEPPER>" `
  TelegramBotToken="<BOT TOKEN>" `
  TelegramBotUsername="<bot username without @>" `
  TelegramWebhookSecret="<WEBHOOK>" `
  DeskChatIds='{"desk-A":"-100111","desk-B":"-100222"}' `
  ControlRoomChatId="-100333" `
  ZoneChatIds='{"T1":"-100444","T4":"-100555"}' `
  AlertEmail="<team email>" `
  DemoMode="true"
```

`EnableRealMap` is optional (default `false`). Set `EnableRealMap="true"` only if you want
the map on Amazon Location instead of CARTO's free tiles; it creates an
`AWS::Location::APIKey` limited to `geo-maps:*` on the default provider (and to your
`FrontendUrl` once that is set). Read its value after deploy with
`aws location describe-key --key-name phir-milenge-map --profile phir --query Key --output text`
and put it in Amplify as `VITE_MAP_API_KEY`. Pricing (ap-south-1, AWS price list): $0.04 per
1,000 map tiles; new accounts get 500,000 tiles a month free for the first 3 months.

`GateChannelId` is optional (default empty). For live gate news, create a **public** Telegram
channel (for example `@YourMelaGates`), add the bot as an admin that can post, and pass
`GateChannelId="@YourMelaGates"`. Every gate or crossing change from the control room is then
posted there, and `/exit` plus the bot's `/map` menu show a "Live gate updates" link.

Crossings (checkpoints) need no setup: their state is stored in the same DynamoDB table
(`CHECKPOINT#<id>`), and the route `POST /checkpoints/{checkpoint_id}` comes with the stack.
The crossings themselves and the walkway network live in `backend/data/walkways.json`.

`ZoneChatIds` is optional (default `{}`): one Telegram group per zone in
`backend/data/zones.json`, for volunteers who have the app closed. Leave it out and alerts
still show in the app. Before a real pilot, replace the demo zones and hotspots in
`backend/data/zones.json` (and the walkways in `backend/data/walkways.json`) with the real
towers, places and lanes, then run
`python scripts/sync_policies.py` (it copies the file to the frontend too).

First deploy takes about 5 minutes. Afterwards:

```powershell
aws cloudformation describe-stacks --stack-name phir-milenge --profile phir --query "Stacks[0].Outputs" --output table
```

Copy the outputs; the next steps use them. If you set `AlertEmail`, confirm the
SNS subscription email.

---

## 8. Point Telegram at the API **(changes the bot)**

```powershell
$hook = "<TelegramWebhookUrl output>"
Invoke-RestMethod -Method Post "https://api.telegram.org/bot$($env:TG_TOKEN)/setWebhook" -Body @{ url = $hook; secret_token = "<WEBHOOK>"; allowed_updates = '["message","callback_query"]' }
```

Check: `Invoke-RestMethod "https://api.telegram.org/bot$($env:TG_TOKEN)/getWebhookInfo"`.

---

Optional, in BotFather: `/setcommands` → pick the bot → send
`map - Which exit gate to use`
`status - Your family's status`
so pilgrims see `/map` in the menu. Anyone can use `/map`; it needs no sign-up.

---

## 9. Create volunteers **(creates users)**

Each volunteer gets a desk, a camp and one group (`desk`, `field` or `admin`).
Cognito emails them a temporary password.

```powershell
$pool = "<UserPoolId output>"
aws cognito-idp admin-create-user --profile phir --user-pool-id $pool --username alice@example.org `
  --user-attributes Name=email,Value=alice@example.org Name=email_verified,Value=true Name=custom:desk_id,Value=desk-A Name=custom:camp_id,Value=camp-1
aws cognito-idp admin-add-user-to-group --profile phir --user-pool-id $pool --username alice@example.org --group-name desk
```

For the minor two-person rule, create **two** desk volunteers at the same desk.
Volunteers cannot change their own desk (the app client can't write those attributes).

---

## 10. Optional: Hindi custom vocabulary for Transcribe **(creates resources)**

Helps the tower listener and voice notes hear district names. No CloudFormation resource
exists for it, so create it by CLI, then redeploy with its name.

```powershell
aws transcribe create-vocabulary --profile phir --region ap-south-1 --vocabulary-name phir-hi `
  --language-code hi-IN --phrases Medinipur Bankura Purulia Gangasagar Kakdwip Namkhana Darbhanga Muzaffarpur
```
```powershell
aws transcribe get-vocabulary --profile phir --region ap-south-1 --vocabulary-name phir-hi --query VocabularyState
```

When it says `READY`, add `TranscribeVocabulary="phir-hi"` to the deploy command and deploy again.

---

## 11. Amplify Hosting for the PWA (console)

1. Push this repo to GitHub (private is fine).
2. AWS console → **Amplify** → *Create new app* → GitHub → pick the repo and branch.
   Tick **"My app is a monorepo"** and set the root to `frontend`. Amplify picks up `amplify.yml`.
3. **Environment variables**: set the `VITE_*` keys from `frontend/.env.example`
   using the stack outputs. Add `VITE_TRANSCRIBE_VOCABULARY=phir-hi` only once step 10's
   vocabulary is `READY`. Never set `VITE_MOCK` here: it turns off sign-in.
4. **Rewrites and redirects** → add: source `</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webmanifest)$)([^.]+$)/>`,
   target `/index.html`, type `200 (Rewrite)`. This makes `/status/<token>`, `/exit` and `/board` links work.
5. When the app URL exists (`https://main.xxxx.amplifyapp.com`), redeploy the stack with
   `FrontendUrl="https://main.xxxx.amplifyapp.com"` so CORS only allows your app.

---

## 12. Check it works

```powershell
Invoke-RestMethod "<HttpApiUrl output>/public/counts"
```

Should return zeros. Then sign in as a field volunteer in the PWA and run the burst
test with that volunteer's **ID token** (the app sends the ID token, not the access
token, because the custom desk and camp attributes are only in the ID token). Copy it
from the browser Network tab: the `Authorization: Bearer …` header on any API call.

```powershell
$env:PM_API_URL = "<HttpApiUrl output>"; $env:PM_ID_TOKEN = "<id token>"; python tests/load_smoke_test.py
```

Things only a live run can confirm (not tested locally):
- Rekognition and Transcribe reading/writing the **KMS-encrypted** bucket with the
  Lambda role's permissions (the roles have `kms:Decrypt` and `kms:GenerateDataKey`).
- Telegram delivery and the desk inline button.
- WebSocket push from Lambda to the status page.

---

## 13. Demo day and teardown

- Keep `DemoMode="true"`: handover reminder after 5 min and escalation after 10 min; search
  alerts widen after 2 and 5 min (half that for children and elderly), hotspot offers expire
  after 45 s, the alert loop ticks every 15 s.
- Switch to `DemoMode="false"` (30 min) for any real pilot.
- To remove everything **(deletes resources and data)**: empty the bucket, then

```powershell
sam delete --stack-name phir-milenge --profile phir --region ap-south-1
```

  The KMS key goes into a 7-day pending-deletion window; the Rekognition collections
  and the DynamoDB table are deleted with the stack.
