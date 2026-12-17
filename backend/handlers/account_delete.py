import json
import os
import re
from itertools import batched
from time import sleep

from botocore.exceptions import ClientError

from common.core import HttpError, body, client, response, user
from common.db_helper import pack, query
from handlers._v5 import http_endpoint

_TASK = "finmate.account_delete"
_JOB_KEY = re.compile(r"JOB#([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})")


def lambda_handler(event, context):
    """Nhận yêu cầu xóa tài khoản hoặc chạy tác vụ xóa bất đồng bộ."""
    if event.get("task") == _TASK and "httpMethod" not in event:
        sub, _ = user(event)
        _delete_account(sub)
        return None
    return _request_delete(event, context)


@http_endpoint
def _request_delete(event):
    sub, _ = user(event)
    if (event["httpMethod"], event["resource"]) != ("POST", "/account/delete"):
        raise HttpError(404, "Không tìm thấy đường dẫn.")
    if body(event) != {"confirm": "XOA"}:
        raise HttpError(400, "Nhập XOA để xác nhận xóa tài khoản.")
    work = {"task": _TASK, "requestContext": {"authorizer": {"claims": {"sub": sub, "token_use": "id"}}}}
    result = client("lambda").invoke(FunctionName=os.environ["AWS_LAMBDA_FUNCTION_NAME"],
                                     InvocationType="Event", Payload=json.dumps(work).encode("utf-8"))
    if result["StatusCode"] != 202:
        raise RuntimeError("account_delete_not_queued")
    return response(202, {"status": "DELETING"})


def _delete_account(sub):
    pool = os.environ["USER_POOL_ID"]
    _delete_media(sub)
    _delete_rows(sub)
    try:
        client("cognito-idp").admin_delete_user(UserPoolId=pool, Username=sub)
    except ClientError as error:
        if error.response["Error"]["Code"] != "UserNotFoundException":
            raise


def _delete_media(sub):
    s3 = client("s3")
    bucket = os.environ["BUCKET_NAME"]
    for directory in ("receipts", "voices"):
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"{directory}/{sub}/")
        for page in pages:
            _delete_objects(s3, bucket, [{"Key": obj["Key"]} for obj in page.get("Contents", [])])
    known_transcripts = (
        {"Key": f"transcripts/{match[1]}.json"}
        for job in query(sub, prefix="JOB#")
        if job.get("sourceType") == "VOICE" and (match := _JOB_KEY.fullmatch(job["SK"]))
    )
    for objects in batched(known_transcripts, 1000):
        _delete_objects(s3, bucket, list(objects))


def _delete_objects(s3, bucket, objects):
    if objects and s3.delete_objects(Bucket=bucket, Delete={"Objects": objects, "Quiet": True}).get("Errors"):
        raise RuntimeError("account_media_delete_failed")


def _delete_rows(sub):
    table, db = os.environ["TABLE_NAME"], client("dynamodb")
    pages = db.get_paginator("query").paginate(
        TableName=table, ConsistentRead=True, KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues=pack({":pk": f"USER#{sub}"}), ProjectionExpression="PK, SK",
    )
    keys = (key for page in pages for key in page["Items"])
    for batch in batched(keys, 25):
        pending = {table: [{"DeleteRequest": {"Key": key}} for key in batch]}
        for attempt in range(8):
            pending = db.batch_write_item(RequestItems=pending).get("UnprocessedItems", {})
            if not pending:
                break
            sleep(0.05 * 2 ** attempt)
        else:
            raise RuntimeError("account_rows_delete_incomplete")
