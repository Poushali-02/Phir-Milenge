# Phir Milenge + Ishaara — AWS Serverless Architecture (`ap-south-1`)

![AWS Serverless Architecture Diagram](C:\Users\rehodra_14\.gemini\antigravity\brain\a9e660ad-3ed8-4010-a80d-f2d5fcc83e17\phir_milenge_aws_architecture_1797777341541.jpg)

---

## AWS Services Used

| Layer | AWS Service | Role in Phir Milenge |
|---|---|---|
| **Frontend Hosting** | **AWS Amplify Hosting** | Hosts the React + Vite + TS PWA (`https://phir-milenge.amplify.app`) |
| **Authentication** | **Amazon Cognito** | User Pool (`desk`, `field`, `admin` groups + `custom:desk_id` / `custom:camp_id`) + Identity Pool (temporary credentials for browser Transcribe streaming) |
| **API Layer** | **Amazon API Gateway** | HTTP API (REST routes + Telegram webhook) & WebSocket API (live family status page updates) |
| **Compute & AuthZ** | **AWS Lambda** (Python 3.12, `arm64`) | 13 serverless functions + deterministic **Cedar** policy engine (`cedarpy`) + Dijkstra walking routes (`routes.py`, `exits.py`) |
| **Async & Workflows** | **Amazon SQS** | `FoundQueue` + `FoundDLQ` for async found-person face/text matching |
| | **AWS Step Functions** | `HandoverStateMachine` (pickup code → 30s/30m reminder → escalation) & `SearchAlertStateMachine` (zone widening) |
| | **Amazon EventBridge** | Triggers `TranscriptDoneFunction` on Transcribe job completion and `PurgeSweepFunction` daily |
| **AI Services** | **Amazon Rekognition** | `MissingCollection` & `FoundCollection` (`IndexFaces`, `SearchFacesByImage`) — proposes candidate pairs only |
| | **Amazon Transcribe** | Live streaming (`bn-IN`, `hi-IN`, `en-IN`) for Ishaara + batch transcription for found-person voice notes |
| **Data & Encryption** | **Amazon DynamoDB** | Single-table store (`StatusIndex`, `QrTokenIndex`, TTL auto-expiry, DynamoDB Streams for vector purge) |
| | **Amazon S3 + AWS KMS** | Customer-managed KMS-encrypted bucket for photos, consent clips, and voice notes (presigned URLs) |
| **Observability** | **Amazon CloudWatch + SNS + AWS Budgets** | DLQ/throttle/handover alarms, SNS email alerts, and \$20 monthly cost budget |
| **External** | **Telegram Bot API** | `@phir_milenge_bot` for `desk-A`, `desk-B`, `Control Room`, and family status alerts |

---

## Exact Request Flow (Mermaid)

```mermaid
flowchart LR
  Users["Volunteers / Families / Public"] --> Amplify["AWS Amplify Hosting (React PWA)"]
  Users --> Cognito["Amazon Cognito (User Pool + Identity Pool)"]
  Amplify -->|"JWT + REST / WebSocket"| APIGW["Amazon API Gateway (HTTP + WS)"]
  Amplify -->|"Temp Credentials (Ishaara)"| Transcribe["Amazon Transcribe"]
  Telegram["Telegram Bot API"] <-->|"Webhook / Bot API"| APIGW
  APIGW --> Lambdas["AWS Lambda (Python 3.12 arm64 + Cedar)"]
  Lambdas --> SQS["Amazon SQS (FoundQueue + DLQ)"]
  SQS --> Worker["Found Worker Lambda"]
  Lambdas --> SFN["AWS Step Functions (Handover & Search Alerts)"]
  SFN --> Lambdas
  EB["Amazon EventBridge"] --> Lambdas
  Lambdas & Worker --> Rek["Amazon Rekognition"]
  Worker --> Transcribe
  Lambdas & Worker --> DDB["Amazon DynamoDB (Single Table + TTL + Streams)"]
  Lambdas & Worker --> S3["Amazon S3 + AWS KMS"]
```
