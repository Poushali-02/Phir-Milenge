"""Desk intake: preventive and reactive family clusters, opaque QR bands, anchor binding.

Routes
  POST /clusters                                   create (or join, if this anchor already has an open one)
  GET  /clusters/{cluster_id}                      read (own desk only)
  POST /clusters/{cluster_id}/nodes                add a member
  POST /clusters/{cluster_id}/nodes/{person_id}/consent   record spoken consent (clip already uploaded)
  POST /clusters/{cluster_id}/nodes/{person_id}/photo     {"action": "upload-url" | "index"}
"""
from __future__ import annotations

import json
import os
import uuid

import boto3

from shared import authz, db, http, notify, search
from shared.audit import AuditLog

repo = db.Repo()
audit = AuditLog(repo.table)
s3 = boto3.client("s3")
rek = boto3.client("rekognition")
sfn = boto3.client("stepfunctions")
SEARCH_STATE_MACHINE_ARN = os.environ.get("SEARCH_STATE_MACHINE_ARN", "")

BUCKET = os.environ.get("MEDIA_BUCKET", "")
MISSING_COLLECTION = os.environ.get("MISSING_COLLECTION", "phir-milenge-missing")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "").rstrip("/")
BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "")


def _cluster_entities(vol: http.Volunteer, cid: str) -> tuple[dict, list[dict]]:
    meta = repo.get_cluster_meta(cid)
    if not meta:
        raise db.NotFound(cid)
    return meta, vol.entities() + [authz.cluster(cid, meta["desk_id"])]


def _member(d: dict) -> db.NewMember:
    if not str(d.get("name", "")).strip():
        raise ValueError("each member needs a name (or a description like 'elderly man, white shawl')")
    age = d.get("age")
    zone = str(d.get("last_seen_zone") or "")
    if zone and not search.zone_of(zone):
        raise ValueError(f"unknown last_seen_zone {zone}")
    ago = d.get("last_seen_minutes_ago")
    seen_at = db.now() - int(ago) * 60 if ago not in (None, "") else None
    return db.NewMember(
        last_seen_zone=zone, last_seen_at=seen_at, share_photo=bool(d.get("share_photo")),
        name=str(d["name"]).strip()[:80], age=int(age) if age not in (None, "") else None,
        marks=str(d.get("marks", ""))[:200], status=d.get("status", db.MISSING),
        with_band=bool(d.get("with_band")), district=str(d.get("district", ""))[:60],
        village=str(d.get("village", ""))[:60], gender=str(d.get("gender", ""))[:10],
    )


def create(event: dict):
    vol = http.volunteer(event)
    http.require(authz.authorize(vol.principal, "CreateCluster", authz.uid("Desk", vol.desk_id),
                                 vol.entities()), "create cluster at this desk")
    b = http.body(event)
    members = [_member(m) for m in b.get("members", [])]
    if not members:
        raise ValueError("members required")
    anchor = str(b.get("anchor_contact", "")).strip()
    if not anchor:
        raise ValueError("anchor_contact (phone or camp number) required")

    res = repo.create_cluster(vol.desk_id, b.get("mode", "reactive"), anchor, members, vol.id)
    cid = res["cluster_id"]
    alerts = _start_alerts(cid, res["nodes"], vol.desk_id)

    bind = uuid.uuid4().hex[:24]
    repo.table.put_item(Item={"PK": f"BIND#{bind}", "SK": "META", "cluster_id": cid,
                              "expires_at": db.now() + 86400})
    audit.append(vol.id, "CreateCluster" if not res["deduplicated"] else "JoinCluster", cid,
                 {"members": len(members), "mode": b.get("mode", "reactive")})
    missing_names = [n.get("name", "?") for n in res["nodes"] if n.get("status") == db.MISSING]
    if missing_names:
        notify.control_room(
            f"NEW MISSING ({cid}, {vol.desk_id}): {', '.join(missing_names)}\n"
            f"Status: Not Found | Family contact: {anchor} | Desk volunteer: {vol.id}"
        )
    return 201, {
        "cluster_id": cid,
        "deduplicated": res["deduplicated"],
        "nodes": [{k: n.get(k) for k in ("person_id", "name", "status", "qr_token")} for n in res["nodes"]],
        "search_alerts": alerts,
        "status_link": f"{FRONTEND_URL}/status/{res['status_link_token']}",
        "telegram_link": f"https://t.me/{BOT_USERNAME}?start={bind}" if BOT_USERNAME else None,
    }


def _start_search(alert_id: str, name: str) -> None:
    if SEARCH_STATE_MACHINE_ARN:
        sfn.start_execution(stateMachineArn=SEARCH_STATE_MACHINE_ARN, name=name,
                            input=json.dumps({"alert_id": alert_id}))


def _start_alerts(cid: str, nodes: list[dict], desk_id: str) -> list[str]:
    """Every member reported missing gets a search alert to volunteers on duty nearby."""
    svc = search.Search(repo)
    started = []
    for n in nodes:
        if n.get("status") != db.MISSING:
            continue
        a = svc.create_alert(cid, repo.get_node(cid, n["person_id"]), desk_id, _start_search)
        if a:
            audit.append("system", "StartSearchAlert", a["alert_id"], {"level": a["level"]})
            started.append(a["alert_id"])
    return started


def read(event: dict):
    vol = http.volunteer(event)
    cid = http.path(event, "cluster_id")
    _, ents = _cluster_entities(vol, cid)
    http.require(authz.authorize(vol.principal, "ReadCluster", authz.uid("Cluster", cid), ents),
                 "read another desk's cluster")
    c = repo.get_cluster(cid)
    c.pop("anchor_hash", None)
    c.pop("anchor_contact", None)
    for n in c["nodes"]:
        for k in ("PK", "SK", "gsi1pk", "gsi1sk"):
            n.pop(k, None)
    return 200, c


def add_node(event: dict):
    vol = http.volunteer(event)
    cid = http.path(event, "cluster_id")
    _, ents = _cluster_entities(vol, cid)
    http.require(authz.authorize(vol.principal, "ReadCluster", authz.uid("Cluster", cid), ents),
                 "change another desk's cluster")
    n = repo.add_node(cid, _member(http.body(event)))
    audit.append(vol.id, "AddNode", f"{cid}/{n['person_id']}")
    _start_alerts(cid, [n], vol.desk_id)
    return 201, {k: n.get(k) for k in ("person_id", "name", "status", "qr_token")}


def consent(event: dict):
    vol = http.volunteer(event)
    cid, pid = http.path(event, "cluster_id"), http.path(event, "person_id")
    _, ents = _cluster_entities(vol, cid)
    http.require(authz.authorize(vol.principal, "ReadCluster", authz.uid("Cluster", cid), ents), "consent")
    b = http.body(event)
    if b.get("said_yes") is not True or not str(b.get("clip_key", "")).startswith(f"consent/{cid}/"):
        raise http.HttpError(422, "spoken 'yes' clip required before any photo is used")
    repo.record_consent(cid, pid, b["clip_key"], vol.id)
    audit.append(vol.id, "RecordConsent", f"{cid}/{pid}", {"clip": b["clip_key"]})
    return 200, {"consent_recorded": True}


def photo(event: dict):
    vol = http.volunteer(event)
    cid, pid = http.path(event, "cluster_id"), http.path(event, "person_id")
    _, ents = _cluster_entities(vol, cid)
    http.require(authz.authorize(vol.principal, "ReadCluster", authz.uid("Cluster", cid), ents),
                 "photos for another desk's cluster")
    node = repo.get_node(cid, pid)
    action = http.body(event).get("action")

    if action == "consent-upload-url":
        key = f"consent/{cid}/{pid}-{uuid.uuid4().hex[:8]}.webm"
        url = s3.generate_presigned_url("put_object", Params={"Bucket": BUCKET, "Key": key,
                                        "ContentType": "audio/webm"}, ExpiresIn=300)
        return 200, {"upload_url": url, "key": key}

    ents = ents + [authz.node(pid, cid, node.get("age"), node.get("consent_recorded", False))]
    http.require(authz.authorize(vol.principal, "IndexFace", authz.uid("Node", pid), ents),
                 "photo before spoken consent is recorded")
    key = f"missing/{cid}/{pid}.jpg"
    if action == "upload-url":
        url = s3.generate_presigned_url("put_object", Params={"Bucket": BUCKET, "Key": key,
                                        "ContentType": "image/jpeg"}, ExpiresIn=300)
        return 200, {"upload_url": url, "key": key}
    if action == "index":
        r = rek.index_faces(CollectionId=MISSING_COLLECTION, ExternalImageId=f"{cid}:{pid}",
                            Image={"S3Object": {"Bucket": BUCKET, "Name": key}},
                            MaxFaces=1, QualityFilter="MEDIUM", DetectionAttributes=[])
        if not r["FaceRecords"]:
            reasons = [u.get("Reasons") for u in r.get("UnindexedFaces", [])]
            raise http.HttpError(422, f"photo not usable, retake it: {reasons or 'no face found'}")
        face_id = r["FaceRecords"][0]["Face"]["FaceId"]
        repo.table.update_item(Key={"PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}"},
                               UpdateExpression="SET face_id = :f, photo_key = :k",
                               ExpressionAttributeValues={":f": face_id, ":k": key})
        audit.append(vol.id, "IndexFace", f"{cid}/{pid}", {"collection": "missing"})
        return 200, {"indexed": True}
    raise ValueError("action must be consent-upload-url, upload-url or index")


ROUTES = {
    "POST /clusters": create,
    "GET /clusters/{cluster_id}": read,
    "POST /clusters/{cluster_id}/nodes": add_node,
    "POST /clusters/{cluster_id}/nodes/{person_id}/consent": consent,
    "POST /clusters/{cluster_id}/nodes/{person_id}/photo": photo,
}


@http.api
def _dispatch(event: dict):
    fn = ROUTES.get(event.get("routeKey", ""))
    if not fn:
        raise http.HttpError(404, "no such route")
    return fn(event)


def handler(event, context):
    return _dispatch(event, context)
