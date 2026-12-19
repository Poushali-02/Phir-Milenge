"""Found intake (band lost or never given). Consent first, then photo + voice note.

Routes
  POST /found/upload-url {"kind": "consent"|"photo"|"voice", "intake_id"?}
  POST /found {intake_id, said_yes, approx_age, marks, typed_district?, name_heard?}

Then, off the request path:
  process()          SQS worker: IndexFaces (found) + SearchFacesByImage (missing), start Transcribe
  transcript_done()  EventBridge "Transcribe Job State Change": rapidfuzz on the transcript

Rekognition and Transcribe only *propose*: their output becomes CandidatePairs in
the desk queue. Nothing here changes a person to reunited or notifies a family.
"""
from __future__ import annotations

import json
import os
import uuid

import boto3
from botocore.exceptions import ClientError

from shared import authz, db, http, ishaara, matcher, notify
from shared.audit import AuditLog
from shared.http import logger

repo = db.Repo()
audit = AuditLog(repo.table)
s3 = boto3.client("s3")
sqs = boto3.client("sqs")
rek = boto3.client("rekognition")
transcribe = boto3.client("transcribe")

BUCKET = os.environ.get("MEDIA_BUCKET", "")
QUEUE_URL = os.environ.get("FOUND_QUEUE_URL", "")
MISSING_COLLECTION = os.environ.get("MISSING_COLLECTION", "phir-milenge-missing")
FOUND_COLLECTION = os.environ.get("FOUND_COLLECTION", "phir-milenge-found")
VOCABULARY = os.environ.get("TRANSCRIBE_VOCABULARY", "")
VOICE_LANGUAGE = os.environ.get("VOICE_NOTE_LANGUAGE", "hi-IN")  # hi-IN | en-IN | bn-IN
FACE_THRESHOLD = float(os.environ.get("FACE_MATCH_THRESHOLD", "90"))
MAX_CANDIDATES = 3

KINDS = {"consent": ("webm", "audio/webm"), "photo": ("jpg", "image/jpeg"), "voice": ("webm", "audio/webm")}


def _key(intake_id: str, kind: str) -> str:
    return f"found/{intake_id}/{kind}.{KINDS[kind][0]}"


def _exists(key: str) -> bool:
    try:
        s3.head_object(Bucket=BUCKET, Key=key)
        return True
    except ClientError:
        return False


# ---------------------------------------------------------------- API


def upload_url(event: dict):
    vol = http.volunteer(event)
    if vol.role not in ("field", "desk"):
        raise http.HttpError(403, "volunteers only")
    b = http.body(event)
    kind = b.get("kind")
    if kind not in KINDS:
        raise ValueError("kind must be consent, photo or voice")
    intake_id = b.get("intake_id") or f"FND-{uuid.uuid4().hex[:12]}"
    if kind != "consent" and not _exists(_key(intake_id, "consent")):
        raise http.HttpError(422, "record the spoken 'yes' first")
    url = s3.generate_presigned_url("put_object", ExpiresIn=300, Params={
        "Bucket": BUCKET, "Key": _key(intake_id, kind), "ContentType": KINDS[kind][1]})
    return 200, {"intake_id": intake_id, "upload_url": url, "key": _key(intake_id, kind)}


def submit(event: dict):
    vol = http.volunteer(event)
    b = http.body(event)
    intake_id = str(b.get("intake_id", ""))
    if not intake_id.startswith("FND-"):
        raise ValueError("intake_id required")
    # Hard consent gate: the volunteer ticked "they said yes" AND the clip exists.
    if b.get("said_yes") is not True or not _exists(_key(intake_id, "consent")):
        raise http.HttpError(422, "no consent recorded: nothing was stored")

    cid, pid = f"FOUND-{intake_id[4:]}", f"F-{intake_id[4:]}"
    age = b.get("approx_age")
    ts = db.now()
    node = {"PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}", "type": "NODE", "cluster_id": cid,
            "person_id": pid, "name": str(b.get("name_heard", ""))[:80],
            "age": int(age) if age not in (None, "") else None, "marks": str(b.get("marks", ""))[:200],
            "district": str(b.get("typed_district", ""))[:60], "status": db.SAFE,
            "consent_recorded": True, "consent_clip": _key(intake_id, "consent"), "consent_by": vol.id,
            "found_at_desk": vol.desk_id, "created_at": ts, "expires_at": db.expiry(ts)}
    meta = {"PK": f"CLUSTER#{cid}", "SK": "META", "type": "CLUSTER", "cluster_id": cid,
            "desk_id": vol.desk_id, "mode": "found", "status": db.CLUSTER_REGISTERED,
            "created_by": vol.id, "created_at": ts, "expires_at": db.expiry(ts)}
    repo.table.put_item(Item={k: v for k, v in meta.items() if v is not None},
                        ConditionExpression="attribute_not_exists(PK)")
    repo.table.put_item(Item={k: v for k, v in node.items() if v is not None})
    audit.append(vol.id, "RecordConsent", f"{cid}/{pid}", {"clip": node["consent_clip"]})

    msg = {"intake_id": intake_id, "cluster_id": cid, "person_id": pid, "desk_id": vol.desk_id,
           "volunteer": {"id": vol.id, "desk_id": vol.desk_id, "camp_id": vol.camp_id, "role": vol.role},
           "photo": _exists(_key(intake_id, "photo")), "voice": _exists(_key(intake_id, "voice")),
           "typed_district": node["district"], "name_heard": node["name"], "age": node["age"]}
    sqs.send_message(QueueUrl=QUEUE_URL, MessageBody=json.dumps(msg))
    pair_id = _from_search_alert(vol, str(b.get("alert_id") or ""), (cid, pid)) if b.get("alert_id") else None
    return 202, {"found_id": pid, "queued": True, "pair_id": pair_id,
                 "next": "Candidates will appear in the desk's verification queue."}


ROUTES = {"POST /found/upload-url": upload_url, "POST /found": submit}


@http.api
def _dispatch(event: dict):
    fn = ROUTES.get(event.get("routeKey", ""))
    if not fn:
        raise http.HttpError(404, "no such route")
    return fn(event)


def handler(event, context):
    return _dispatch(event, context)


# ---------------------------------------------------------------- matching


def _propose(desk_id: str, found: tuple[str, str], missing_cid: str, missing_pid: str,
             source: str, score: float, found_by: str = "") -> str | None:
    try:
        node = repo.get_node(missing_cid, missing_pid)
    except db.NotFound:
        return None
    if node["status"] != db.MISSING:
        return None
    pair = repo.create_pair(desk_id, (missing_cid, missing_pid), found, source, score)
    try:
        extra = {"found_at_desk": desk_id}
        if found_by:
            extra["found_by"] = found_by
        repo.set_node_status(missing_cid, missing_pid, db.FOUND_UNVERIFIED, **extra)
    except db.TransitionError:
        pass  # someone else proposed them first; both pairs stay in the queue
    audit.append("system", "ProposePair", pair["pair_id"], {"source": source, "score": round(score, 1)})
    notify.control_room(
        f"POSSIBLE MATCH ({missing_cid}): {node.get('name', '?')} via {source} ({round(score, 1)}%)\n"
        f"At {desk_id} | Found volunteer: {found_by or 'system'}"
    )
    return pair["pair_id"]


def _from_search_alert(vol: http.Volunteer, alert_id: str, found: tuple[str, str]) -> str | None:
    """A searching volunteer tapped "Found them": propose that exact person to the desk.

    Cedar must still let this volunteer see the alert (on duty in a zone it reached,
    person still missing). The desk verifies as for any other pair.
    """
    from shared import search
    svc = search.Search(repo)
    a = svc.get_alert(alert_id)
    if not a:
        raise http.HttpError(404, "no such search alert")
    duty = svc.get_duty(vol.id)
    ok = authz.authorize(vol.principal, "ViewSearchAlert", authz.uid("SearchAlert", alert_id),
                         vol.entities(duty["zone"] if duty else None) +
                         [authz.search_alert(alert_id, a["desk_id"], a["zones"], svc.is_open(a),
                                             a.get("photo_shared", False))]).allowed
    if not ok:
        raise http.HttpError(403, "not allowed: this alert is not in your zone or the person is no longer missing")
    pair_id = _propose(vol.desk_id, found, a["cluster_id"], a["person_id"], "search_alert", 0.0)
    if pair_id:
        audit.append(vol.id, "SearchFoundPair", alert_id, {"pair": pair_id})
        notify.family_update(repo, a["cluster_id"],
                             "A volunteer may have found your family member. A desk is checking now; "
                             "stay where you are.", kind="found")
    return pair_id


def _text_candidates(text: str, district: str, age) -> list[ishaara.Candidate]:
    """Name/place/age matching against every missing person (deterministic)."""
    probe = " ".join(x for x in (text, district, f"umar {age} saal" if age else "") if x)
    return [c for c in ishaara.score_segment(probe, repo.list_missing()) if c.score >= 80][:MAX_CANDIDATES]


def process(event, context):
    """SQS batch worker. Partial batch failures are reported so only bad messages retry."""
    failures = []
    for rec in event.get("Records", []):
        try:
            _process_one(json.loads(rec["body"]))
        except Exception:
            logger.exception("found intake failed")
            failures.append({"itemIdentifier": rec["messageId"]})
    return {"batchItemFailures": failures}


def _process_one(m: dict) -> None:
    cid, pid, desk_id = m["cluster_id"], m["person_id"], m["desk_id"]
    v = m["volunteer"]
    vol = http.Volunteer(v["id"], v["desk_id"], v["camp_id"], v["role"])
    node = repo.get_node(cid, pid)
    ents = vol.entities() + [authz.cluster(cid, desk_id),
                             authz.node(pid, cid, node.get("age"), node.get("consent_recorded", False))]
    if not authz.authorize(vol.principal, "IndexFace", authz.uid("Node", pid), ents).allowed:
        logger.warning("consent check failed in worker; dropping media", extra={"node": pid})
        return

    if m.get("photo"):
        image = {"S3Object": {"Bucket": BUCKET, "Name": _key(m["intake_id"], "photo")}}
        r = rek.index_faces(CollectionId=FOUND_COLLECTION, ExternalImageId=f"{cid}:{pid}", Image=image,
                            MaxFaces=1, QualityFilter="MEDIUM", DetectionAttributes=[])
        if r["FaceRecords"]:
            repo.table.update_item(Key={"PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}"},
                                   UpdateExpression="SET face_id = :f",
                                   ExpressionAttributeValues={":f": r["FaceRecords"][0]["Face"]["FaceId"]})
            hits = rek.search_faces_by_image(CollectionId=MISSING_COLLECTION, Image=image,
                                             FaceMatchThreshold=FACE_THRESHOLD, MaxFaces=MAX_CANDIDATES,
                                             QualityFilter="MEDIUM")
            for h in hits.get("FaceMatches", []):
                ext = h["Face"].get("ExternalImageId", "")
                if ":" in ext:
                    mc, mp = ext.split(":", 1)
                    _propose(desk_id, (cid, pid), mc, mp, "rekognition", h["Similarity"], found_by=vol.id)

    for c in _text_candidates(m.get("name_heard", ""), m.get("typed_district", ""), m.get("age")):
        _propose(desk_id, (cid, pid), c.cluster_id, c.person_id, "typed_details", c.score, found_by=vol.id)

    if m.get("voice"):
        job = f"phir-{m['intake_id']}"
        repo.table.put_item(Item={"PK": f"INTAKE#{job}", "SK": "META", **{k: m[k] for k in
                                  ("cluster_id", "person_id", "desk_id", "typed_district")},
                                  "age": m.get("age") or 0, "expires_at": db.expiry()})
        transcribe.start_transcription_job(
            TranscriptionJobName=job,
            Media={"MediaFileUri": f"s3://{BUCKET}/{_key(m['intake_id'], 'voice')}"},
            LanguageCode=VOICE_LANGUAGE,
            OutputBucketName=BUCKET, OutputKey=f"transcripts/{job}.json",
            **({"Settings": {"VocabularyName": VOCABULARY}} if VOCABULARY and VOICE_LANGUAGE == "hi-IN" else {}),
        )


def transcript_done(event, context):
    """EventBridge: Transcribe job finished. Match the 'name and village' voice note."""
    detail = event.get("detail", {})
    job = detail.get("TranscriptionJobName", "")
    if not job.startswith("phir-FND-") or detail.get("TranscriptionJobStatus") != "COMPLETED":
        return
    ctx = repo.table.get_item(Key={"PK": f"INTAKE#{job}", "SK": "META"}).get("Item")
    if not ctx:
        return
    obj = s3.get_object(Bucket=BUCKET, Key=f"transcripts/{job}.json")
    data = json.loads(obj["Body"].read())
    text = " ".join(t["transcript"] for t in data["results"]["transcripts"])
    places = [p.district for p in matcher.match_district(text) if p.confident]
    district = ctx.get("typed_district") or (places[0] if places else "")
    repo.table.update_item(Key={"PK": f"CLUSTER#{ctx['cluster_id']}", "SK": f"NODE#{ctx['person_id']}"},
                           UpdateExpression="SET transcript = :t, district_heard = :d",
                           ExpressionAttributeValues={":t": text[:500], ":d": district})
    for c in _text_candidates(text, district, int(ctx.get("age") or 0) or None):
        _propose(ctx["desk_id"], (ctx["cluster_id"], ctx["person_id"]), c.cluster_id, c.person_id,
                 "voice_note", c.score)
