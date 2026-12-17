import json
import os
import re
from datetime import datetime
from urllib.parse import unquote_plus

from common.core import MEDIA, USER_PATTERN, client
from botocore.exceptions import ClientError

from common.db_helper import get, pack

FILE_PATTERN = re.compile(r"([0-9]{8}T[0-9]{12}Z)_([a-f0-9]{32})\.([a-z0-9]+)")
MEDIA_LIMIT = 5 * 1024 * 1024
RECEIPT_LIMIT = 7 * 512 * 1024


def job_key(s3_key):
    return "UPLOAD#" + s3_key


def parse_key(key, expected):
    parts = key.split("/")
    directory = {"receipt": "receipts", "voice": "voices"}[expected]
    if len(parts) != 3 or parts[0] != directory or not USER_PATTERN.fullmatch(parts[1]):
        return None
    match = FILE_PATTERN.fullmatch(parts[2])
    if not match or match[3] not in MEDIA[expected].values():
        return None
    return parts[1], match[1], match[2], match[3]


def records(event, kind):
    for record in event.get("Records", []):
        storage = record["s3"]
        if storage["bucket"]["name"] != os.environ["BUCKET_NAME"]:
            continue
        obj = storage["object"]
        key = unquote_plus(obj["key"])
        parsed = parse_key(key, kind)
        if not parsed:
            continue
        sub, timestamp, upload_id, extension = parsed
        item = get(sub, job_key(key))
        if not item or item["status"] != "PENDING":
            continue
        limit = RECEIPT_LIMIT if kind == "receipt" else MEDIA_LIMIT
        if not 0 < obj["size"] <= limit:
            status(item, "FAILED", "Tệp rỗng hoặc vượt giới hạn tải lên.")
            continue
        yield key, sub, timestamp, upload_id, extension, item


def status(item, state, message=None, *, review=None):
    # Update only the original record while it is still pending.
    try:
        client("dynamodb").update_item(
            TableName=os.environ["TABLE_NAME"], Key=pack({k: item[k] for k in ("PK", "SK")}),
            UpdateExpression="SET #state = :state" + (", #message = :message" if message else "")
            + (", transcript = :transcript, draftRows = :rows, reviewVersion = :version" if review else ""),
            ExpressionAttributeNames={"#state": "status", **({"#message": "message"} if message else {})},
            ExpressionAttributeValues=pack({":state": state, ":pending": "PENDING",
                                            **({":message": message} if message else {}),
                                            **({":transcript": review["transcript"], ":rows": review["rows"],
                                                ":version": 1} if review else {})}),
            ConditionExpression="#state = :pending",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def created(item):
    return datetime.fromisoformat(item["createdAt"])


def transcript_text(name):
    result = client("s3").get_object(Bucket=os.environ["BUCKET_NAME"], Key=f"transcripts/{name}.json")
    stream = result["Body"]
    try:
        transcript = json.load(stream)
        return " ".join(entry["transcript"] for entry in transcript["results"]["transcripts"]).strip()
    finally:
        stream.close()
