"""Remove Rekognition face vectors whose person record is gone.

stream_handler  DynamoDB Stream (REMOVE events, incl. TTL expiry): delete that node's face at once
sweep_handler   daily schedule: any face whose node no longer exists is deleted (backstop)

S3 Lifecycle deletes the photos/clips/voice notes; DynamoDB TTL deletes the
records; this deletes the vectors, so nothing outlives the 7-day window.
"""
from __future__ import annotations

import os

import boto3

from shared import db
from shared.http import logger

repo = db.Repo()
rek = boto3.client("rekognition")

COLLECTIONS = [os.environ.get("MISSING_COLLECTION", "phir-milenge-missing"),
               os.environ.get("FOUND_COLLECTION", "phir-milenge-found")]


def stream_handler(event, context):
    deleted = 0
    for rec in event.get("Records", []):
        if rec.get("eventName") != "REMOVE":
            continue
        old = rec.get("dynamodb", {}).get("OldImage", {})
        face = old.get("face_id", {}).get("S")
        if not face:
            continue
        cid = old.get("cluster_id", {}).get("S", "")
        coll = COLLECTIONS[1] if cid.startswith("FOUND-") else COLLECTIONS[0]
        rek.delete_faces(CollectionId=coll, FaceIds=[face])
        deleted += 1
    logger.info("stream purge", extra={"deleted": deleted})
    return {"deleted": deleted}


def sweep_handler(event, context):
    deleted = 0
    for coll in COLLECTIONS:
        orphans, kw = [], {"CollectionId": coll, "MaxResults": 1000}
        while True:
            r = rek.list_faces(**kw)
            for f in r.get("Faces", []):
                ext = f.get("ExternalImageId", "")
                cid, _, pid = ext.partition(":")
                try:
                    node = repo.get_node(cid, pid) if pid else None
                except db.NotFound:
                    node = None
                expired = node is not None and int(node.get("expires_at", 0)) < db.now()
                if node is None or expired:
                    orphans.append(f["FaceId"])
            if "NextToken" not in r:
                break
            kw["NextToken"] = r["NextToken"]
        for i in range(0, len(orphans), 4096):
            rek.delete_faces(CollectionId=coll, FaceIds=orphans[i:i + 4096])
        deleted += len(orphans)
    logger.info("sweep purge", extra={"deleted": deleted})
    return {"deleted": deleted}
