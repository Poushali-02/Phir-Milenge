# AWS & Telegram Integration Status

> **Security note:** Secrets (`PickupCodePepper`, `TelegramBotToken`, `TelegramWebhookSecret`, IAM access keys, and temporary passwords) are intentionally omitted from this file so it is safe to commit to Git. Ask the repo owner for them via a secure channel when redeploying.

---

## 1. AWS Account & CLI Setup
- **Region:** `ap-south-1` (Asia Pacific – Mumbai)
- **AWS Account ID:** `962958325820`
- **Root MFA:** Enabled
- **IAM Admin User:** `phir-milenge-admin` (`AdministratorAccess`, CLI profile name: `phir`)
- **Budget Alert:** Monthly cost budget set at **\$20** (`phir-milenge-20`)

---

## 2. Deployed SAM Backend Stack (`phir-milenge`)
Deployed via `sam build` + `sam deploy --profile phir` (Python 3.12, `arm64` Lambdas, `DemoMode="true"`, `EnableBedrock="false"`, `RetentionDays="7"`).

### Stack Outputs
| Resource | Value |
|---|---|
| **HTTP API URL** | `https://5y5gcifr15.execute-api.ap-south-1.amazonaws.com/prod` |
| **WebSocket API URL** | `wss://51sw4wmbl6.execute-api.ap-south-1.amazonaws.com/prod` |
| **Telegram Webhook URL** | `https://5y5gcifr15.execute-api.ap-south-1.amazonaws.com/prod/telegram/webhook` |
| **Cognito User Pool ID** | `ap-south-1_L81cisCtZ` |
| **Cognito App Client ID** | `2ff175r1eenn4mrv7htcqfffu7` |
| **Cognito Identity Pool ID** | `ap-south-1:3c702264-0493-49c6-acac-d03ebbbeb3b3` |
| **DynamoDB Table** | `phir-milenge-Table-3JDHBIPGMEN1` |
| **S3 Media Bucket (KMS-encrypted)** | `phir-milenge-mediabucket-d8phjuydo6ew` |
| **Handover State Machine ARN** | `arn:aws:states:ap-south-1:962958325820:stateMachine:HandoverStateMachine-8Rkyryu0XMHQ` |

---

## 3. Frontend Hosting (AWS Amplify)
- **Live PWA URL:** `https://phir-milenge.amplify.app`
- **Repo / Branch:** `Rehodra/Phir-Milenge` (`main`, monorepo root: `frontend`)
- **CORS (`FrontendUrl`):** Configured on the SAM stack to allow `https://phir-milenge.amplify.app`
- **Amplify Environment Variables configured:**
  - `VITE_API_URL=https://5y5gcifr15.execute-api.ap-south-1.amazonaws.com/prod`
  - `VITE_WS_URL=wss://51sw4wmbl6.execute-api.ap-south-1.amazonaws.com/prod`
  - `VITE_REGION=ap-south-1`
  - `VITE_USER_POOL_ID=ap-south-1_L81cisCtZ`
  - `VITE_USER_POOL_CLIENT_ID=2ff175r1eenn4mrv7htcqfffu7`
  - `VITE_IDENTITY_POOL_ID=ap-south-1:3c702264-0493-49c6-acac-d03ebbbeb3b3`

---

## 4. Cognito Volunteer Accounts
Created in User Pool `ap-south-1_L81cisCtZ` (all assigned `custom:desk_id=desk-A`, `custom:camp_id=camp-1`):

| Email | Role Group | Purpose |
|---|---|---|
| `rehodra14+desk1@gmail.com` | `desk` | Desk volunteer 1 (intake, verify, 1st minor approval) |
| `rehodra14+desk2@gmail.com` | `desk` | Desk volunteer 2 (2nd minor approval, found intake) |
| `rehodra14+field1@gmail.com` | `field` | Field volunteer (QR scan, found person, tower listener) |

---

## 5. Telegram Bot Integration
- **Bot Username:** `@phir_milenge_bot`
- **Webhook:** Registered to `https://5y5gcifr15.execute-api.ap-south-1.amazonaws.com/prod/telegram/webhook` with `secret_token` verification.
- **Configured Group Routing:**
  - `desk-A` (`Desk-A PHIR MILENGE`): `-5378677633`
  - `desk-B` (`Desk-B PHIR MILENGE`): `-5222335909`
  - `ControlRoomChatId` (`Control Room- PHIR MILENGE`): `-5564393259`

---

## 6. Pending Optional Items & Post-Demo Teardown
- **Optional:** Add `frontend/amplify.jsonc` if direct deep-links (`/board`, `/status/<token>`) are needed on Amplify Gen 3.
- **Optional:** Create `phir-hi` Hindi custom vocabulary in Amazon Transcribe (see `docs/AWS_SETUP.md` Step 10).
- **Post-Hackathon Teardown:**
  1. Empty S3 bucket `phir-milenge-mediabucket-d8phjuydo6ew` in the AWS Console.
  2. Run `sam delete --stack-name phir-milenge --profile phir --region ap-south-1`.
  3. Delete the Amplify app in the Amplify Console and run `/revoke` in `@BotFather`.
