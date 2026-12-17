import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from moto import mock_aws

from common import bedrock_helper, budget_alert, db_helper
from common.core import client
from handlers import account_delete, budget_income_category, expense_crud, jobs, me
from handlers import process_transcript, receipt_processor, start_transcribe, text_expense
from test_finmate import BUCKET, OTHER, SUB, TABLE, event, payload

DAY = date(2026, 11, 30)
MONTH = "2026-11"
TOPIC = "arn:aws:sns:us-east-1:123456789012:finmate-pytest"
BILL = {"merchant": "Bánh mì", "categoryId": "food", "amount": 12000, "spentDate": DAY.isoformat()}


@pytest.fixture
def storage(monkeypatch):
    client.cache_clear()
    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        monkeypatch.setenv("TABLE_NAME", TABLE)
        monkeypatch.setenv("BUCKET_NAME", BUCKET)
        monkeypatch.setenv("SNS_TOPIC_ARN", TOPIC)
        db, s3 = client("dynamodb"), client("s3")
        db.create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": field, "AttributeType": "S"}
                                  for field in ("PK", "SK", "GSI1PK", "GSI1SK", "GSI2PK", "GSI2SK")],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{"IndexName": "GSI1", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"},
                                                   {"AttributeName": "GSI1SK", "KeyType": "RANGE"}]},
                                    {"IndexName": "GSI2", "Projection": {"ProjectionType": "KEYS_ONLY"},
                                     "KeySchema": [{"AttributeName": "GSI2PK", "KeyType": "HASH"},
                                                   {"AttributeName": "GSI2SK", "KeyType": "RANGE"}]}],
        )
        s3.create_bucket(Bucket=BUCKET)
        try:
            yield db, s3
        finally:
            client.cache_clear()


@pytest.fixture
def sns_mock(monkeypatch):
    publisher = Mock()
    monkeypatch.setattr(me, "client", lambda service: publisher if service == "sns" else client(service))
    monkeypatch.setattr(budget_alert, "client", lambda service, **options: {"sns": publisher}[service])
    return publisher


def _expense(body=None, sub=SUB):
    request = event("POST", "/expenses", BILL if body is None else body, sub=sub)
    return payload(expense_crud.lambda_handler_v5(request, None), 201)["expense"]


def _read_expenses(month=MONTH):
    request = event("GET", "/expenses", queryStringParameters={"month": month})
    return payload(expense_crud.lambda_handler_v5(request, None))


def _ai_output(monkeypatch, row, *, fence=False):
    row = {"items": [], "note": "", "confidence": 0.9, "needsReview": False, **row}
    output = json.dumps({"transactions": [row]}, ensure_ascii=False)
    if fence:
        output = f"```json\n{output}\n```"
    runtime = Mock()
    runtime.converse.return_value = {
        "stopReason": "end_turn",
        "output": {"message": {"content": [{"text": output}]}},
    }
    monkeypatch.setattr(bedrock_helper, "client", lambda service, **options: {"bedrock-runtime": runtime}[service])
    return runtime


def _freeze_db_time(monkeypatch, instant):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(db_helper, "datetime", FrozenDatetime)


def test_job_confirm_replay_creates_expenses_once(storage):
    identifier = str(uuid4())
    db_helper.put_job(SUB, {"jobId": identifier, "sourceType": "TEXT", "status": "PREVIEW", "draft": [BILL]})
    request = event("POST", "/jobs/{jobId}/confirm", {"transactions": [BILL]}, pathParameters={"jobId": identifier})
    assert payload(jobs.lambda_handler(request, None), 201)["createdCount"] == 1
    assert db_helper.get_job(SUB, identifier)["status"] == "CONFIRMED"
    assert payload(jobs.lambda_handler(request, None), 409)["error"]["code"] == "CONFLICT"
    saved = _read_expenses()
    assert len(saved["items"]) == 1
    assert saved["totalSpent"] == BILL["amount"]


def test_patch_with_stale_version_preserves_committed_expense(storage):
    original = _expense()
    path = {"sk": original["sk"]}
    accepted = event("PATCH", "/expenses/{sk}", {"version": 1, "amount": 18000}, pathParameters=path)
    assert payload(expense_crud.lambda_handler_v5(accepted, None))["expense"]["version"] == 2
    rejected = event("PATCH", "/expenses/{sk}", {"version": 1, "amount": 21000}, pathParameters=path)
    assert payload(expense_crud.lambda_handler_v5(rejected, None), 409)["error"]["code"] == "CONFLICT"
    saved = db_helper.get(SUB, original["sk"])
    assert (saved["version"], saved["amount"]) == (Decimal(2), Decimal(18000))


def test_budget_sends_each_threshold_once(storage, sns_mock):
    db_helper.put(db_helper.new_item(SUB, "PROFILE", notifyEmail=True))
    payload(budget_income_category.lambda_handler(event("PUT", "/budget", {"month": MONTH, "monthlyLimit": 50000}), None))
    _expense({**BILL, "amount": 40000})
    budget_alert.check_budget_alerts(SUB, MONTH)
    assert sns_mock.publish.call_count == 1
    assert not db_helper.get(SUB, f"BUDGET#{MONTH}")["alertSent100"]
    _expense({**BILL, "amount": 10000})
    budget_alert.check_budget_alerts(SUB, MONTH)
    assert sns_mock.publish.call_count == 2
    assert ["80%" in call.kwargs["Message"] for call in sns_mock.publish.call_args_list] == [True, False]
    assert "100%" in sns_mock.publish.call_args.kwargs["Message"]
    assert sorted(row["type"] for row in db_helper.query(SUB, prefix="NOTIF#")) == ["BUDGET_100", "BUDGET_80"]


def test_text_idempotency_returns_original_job(storage, monkeypatch):
    _freeze_db_time(monkeypatch, datetime(2026, 11, 30, 10, tzinfo=UTC))
    runtime = _ai_output(monkeypatch, BILL)
    request = event("POST", "/expenses/text", {"text": "Bánh mì 12k"}, headers={"Idempotency-Key": "pytest-repeat"})
    first = payload(text_expense.lambda_handler_v5(request, None), 201)
    second = payload(text_expense.lambda_handler_v5(request, None), 201)
    assert first == second
    assert db_helper.get_job(SUB, first["jobId"])["status"] == "PREVIEW"
    assert len(list(db_helper.query(SUB, prefix="JOB#"))) == 1
    runtime.converse.assert_called_once()


def test_bedrock_decodes_fenced_json(monkeypatch):
    runtime = _ai_output(monkeypatch, BILL, fence=True)
    [row] = bedrock_helper.parse_expenses("TEXT", "Bánh mì 12k", DAY, DAY - timedelta(days=1))
    assert (row["merchant"], row["categoryId"], row["amount"]) == ("Bánh mì", "food", Decimal(12000))
    assert not row["needsReview"]
    runtime.converse.assert_called_once()


@pytest.mark.parametrize("changes,expected_amount", [
    ({"amount": -1}, Decimal(-1)),
    ({"amount": 12000.5}, None),
    ({"amount": 50_000_001}, Decimal(50_000_001)),
    ({"spentDate": "2026-02-30"}, Decimal(12000)),
    ({"spentDate": (DAY - timedelta(days=61)).isoformat()}, Decimal(12000)),
    ({"spentDate": (DAY + timedelta(days=2)).isoformat()}, Decimal(12000)),
], ids=["negative", "fractional", "over-limit", "impossible-date", "too-old", "too-far-in-future"])
def test_invalid_ai_rows_stay_in_review(storage, monkeypatch, changes, expected_amount):
    _freeze_db_time(monkeypatch, datetime(2026, 11, 30, 10, tzinfo=UTC))
    _ai_output(monkeypatch, {**BILL, **changes})
    request = event("POST", "/expenses/text", {"text": "Bánh mì"}, headers={"Idempotency-Key": "pytest-review"})
    result = payload(text_expense.lambda_handler_v5(request, None), 201)
    [row] = db_helper.get_job(SUB, result["jobId"])["draft"]
    assert result["status"] == "PREVIEW"
    assert row["needsReview"]
    assert (row["amount"], row["spentDate"]) == (expected_amount, DAY.isoformat())
    assert list(db_helper.query(SUB, prefix="EXPENSE#")) == []


@pytest.mark.parametrize("changes", [{"amount": -1}, {"amount": 12000.5}, {"spentDate": "2026-02-30"}],
                         ids=["negative", "fractional", "impossible-date"])
def test_invalid_manual_expenses_return_400(storage, changes):
    response = expense_crud.lambda_handler_v5(event("POST", "/expenses", {**BILL, **changes}), None)
    assert payload(response, 400)["error"]["code"] == "VALIDATION_ERROR"
    assert list(db_helper.query(SUB, prefix="EXPENSE#")) == []


def test_sns_subscription_and_messages_filter_by_cognito_subject(storage, sns_mock):
    for sub in (SUB, OTHER):
        request = event("PUT", "/me", {"notifyEmail": True}, sub=sub)
        request["requestContext"]["authorizer"]["claims"]["email"] = f"{sub}@example.invalid"
        payload(me.lambda_handler(request, None))
        payload(budget_income_category.lambda_handler(
            event("PUT", "/budget", {"month": MONTH, "monthlyLimit": 15000}, sub=sub), None))
        _expense(sub=sub)
    assert [json.loads(call.kwargs["Attributes"]["FilterPolicy"])
            for call in sns_mock.subscribe.call_args_list] == [{"userId": [SUB]}, {"userId": [OTHER]}]
    assert [call.kwargs["MessageAttributes"]["userId"] for call in sns_mock.publish.call_args_list] == [
        {"DataType": "String", "StringValue": SUB}, {"DataType": "String", "StringValue": OTHER}]
    assert all(call.kwargs["TopicArn"] == TOPIC for call in sns_mock.publish.call_args_list)


def test_account_worker_removes_dynamo_batches_and_only_owned_s3_files(storage, monkeypatch):
    db, s3 = storage
    for index in range(26):
        db_helper.put(db_helper.new_item(SUB, f"USAGE#{index:02}"))
    db_helper.put(db_helper.new_item(OTHER, "PROFILE"))
    voice = str(uuid4())
    db_helper.put_job(SUB, {"jobId": voice, "sourceType": "VOICE", "status": "PREVIEW"})
    owned = [f"receipts/{SUB}/invoice.jpg", f"voices/{SUB}/{voice}.webm", f"transcripts/{voice}.json"]
    other = [f"receipts/{OTHER}/invoice.jpg", f"voices/{OTHER}/voice.webm"]
    for key in owned + other:
        s3.put_object(Bucket=BUCKET, Key=key, Body=b"fixture")
    worker, cognito = Mock(), Mock()
    worker.invoke.return_value = {"StatusCode": 202}
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "pytest-account-worker")
    monkeypatch.setenv("USER_POOL_ID", "us-east-1_pytest")
    services = {"lambda": worker, "cognito-idp": cognito, "dynamodb": db, "s3": s3}
    monkeypatch.setattr(account_delete, "client", services.__getitem__)
    batches = Mock(wraps=db.batch_write_item)
    monkeypatch.setattr(db, "batch_write_item", batches)

    def after_cleanup(**kwargs):
        assert db.scan(TableName=TABLE, Select="COUNT")["Count"] == 1
        assert db_helper.get(OTHER, "PROFILE") is not None
        assert {entry["Key"] for entry in s3.list_objects_v2(Bucket=BUCKET)["Contents"]} == set(other)

    cognito.admin_delete_user.side_effect = after_cleanup
    request = event("POST", "/account/delete", {"confirm": "XOA"})
    assert payload(account_delete.lambda_handler(request, None), 202)["status"] == "DELETING"
    cognito.admin_delete_user.assert_not_called()
    worker.invoke.assert_called_once()
    queued = worker.invoke.call_args.kwargs
    assert queued["InvocationType"] == "Event"
    account_delete.lambda_handler(json.loads(queued["Payload"]), None)
    assert [len(call.kwargs["RequestItems"][TABLE]) for call in batches.call_args_list] == [25, 2]
    cognito.admin_delete_user.assert_called_once_with(UserPoolId="us-east-1_pytest", Username=SUB)


def test_vietnam_midnight_records_expense_in_december(storage, monkeypatch):
    instant = datetime(2026, 11, 30, 17, 30, tzinfo=UTC)
    _freeze_db_time(monkeypatch, instant)
    result = _expense({key: value for key, value in BILL.items() if key != "spentDate"})
    assert (result["spentDate"], result["monthKey"]) == ("2026-12-01", "2026-12")
    assert result["createdAt"] == "2026-12-01T00:30:00+07:00"
    assert db_helper.get(SUB, result["sk"])["monthKey"] == "2026-12"
    assert _read_expenses("2026-11")["totalSpent"] == 0
    assert _read_expenses("2026-12")["totalSpent"] == BILL["amount"]


def test_receipt_and_voice_processors_use_mocked_ai_services(storage, monkeypatch):
    _, s3 = storage
    identifier, voice_id = str(uuid4()), str(uuid4())
    key = f"receipts/{SUB}/{identifier}.jpg"
    voice = f"voices/{SUB}/{voice_id}.webm"
    transcript = f"transcripts/{voice_id}.json"
    for job_id, kind, object_key in ((identifier, "RECEIPT", key), (voice_id, "VOICE", voice)):
        db_helper.put_job(SUB, {"jobId": job_id, "sourceType": kind, "status": "AWAITING_UPLOAD", "s3Key": object_key})
        s3.put_object(Bucket=BUCKET, Key=object_key, Body=b"dummy")

    def upload(object_key):
        return {"Records": [{"eventSource": "aws:s3", "eventName": "ObjectCreated:Post",
                             "s3": {"bucket": {"name": BUCKET}, "object": {"key": object_key}}}]}

    textract, transcribe = Mock(), Mock()
    textract.analyze_expense.return_value = {"ExpenseDocuments": [{"SummaryFields": [], "LineItemGroups": []}]}
    lookup = {"textract": textract, "transcribe": transcribe, "s3": s3}
    for handler in (receipt_processor, start_transcribe, process_transcript):
        monkeypatch.setattr(handler, "client", lookup.__getitem__)
    runtime = _ai_output(monkeypatch, BILL)
    receipt_processor.lambda_handler(upload(key), None)
    start_transcribe.lambda_handler(upload(voice), None)
    textract.analyze_expense.assert_called_once_with(Document={"S3Object": {"Bucket": BUCKET, "Name": key}})
    transcribe.start_transcription_job.assert_called_once()
    assert transcribe.start_transcription_job.call_args.kwargs["OutputKey"] == transcript
    transcribe.get_transcription_job.return_value = {"TranscriptionJob": {
        "TranscriptionJobName": f"fm__{voice_id}", "TranscriptionJobStatus": "COMPLETED",
        "Media": {"MediaFileUri": f"s3://{BUCKET}/{voice}"},
    }}
    s3.put_object(Bucket=BUCKET, Key=transcript, Body=json.dumps({"results": {"transcripts": [{"transcript": "Bánh mì 12k"}]}}))
    process_transcript.lambda_handler({
        "source": "aws.transcribe", "detail-type": "Transcribe Job State Change",
        "detail": {"TranscriptionJobName": f"fm__{voice_id}", "TranscriptionJobStatus": "COMPLETED"},
    }, None)
    assert db_helper.get_job(SUB, identifier)["status"] == "PREVIEW"
    assert db_helper.get_job(SUB, voice_id)["status"] == "PREVIEW"
    transcribe.get_transcription_job.assert_called_once_with(TranscriptionJobName=f"fm__{voice_id}")
    assert runtime.converse.call_count == 2
