import base64
import io
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from common.bedrock_helper import InvalidExtraction
from common.db_helper import get, get_job, new_item, put, put_job, query
from handlers import generate_upload_url, process_transcript, receipt_processor, start_transcribe, text_expense
from test_finmate import BUCKET, OTHER, SUB, event, payload


_DRAFT = [{"merchant": "Bánh mì", "categoryId": "food", "amount": Decimal(20000), "needsReview": False}]


class V5IngestionTest(unittest.TestCase):
    def setUp(self):
        from test_finmate import FinMateTest

        fixture = FinMateTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.usage_key = "USAGE#" + datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat()

    def _media_job(self, source, *, processing=False):
        job_id = str(uuid4())
        key = f"receipts/{SUB}/{job_id}.jpg" if source == "RECEIPT" else f"voices/{SUB}/{job_id}.webm"
        fields = {"transcribeJobName": f"fm__{job_id}"} if processing and source == "VOICE" else {}
        put_job(SUB, {"jobId": job_id, "status": "PROCESSING" if processing else "AWAITING_UPLOAD",
                      "sourceType": source, "s3Key": key, **fields})
        return job_id, key

    @staticmethod
    def _s3_event(key, bucket=BUCKET):
        return {"Records": [{"eventSource": "aws:s3", "eventName": "ObjectCreated:Post",
                             "s3": {"bucket": {"name": bucket}, "object": {"key": key}}}]}

    @staticmethod
    def _transcribe_event(job_id, status):
        return {"source": "aws.transcribe", "detail-type": "Transcribe Job State Change",
                "detail": {"TranscriptionJobName": f"fm__{job_id}", "TranscriptionJobStatus": status}}

    @staticmethod
    def _provider_job(job_id, key, status, bucket=BUCKET):
        return {"TranscriptionJob": {"TranscriptionJobName": f"fm__{job_id}", "TranscriptionJobStatus": status,
                                     "Media": {"MediaFileUri": f"s3://{bucket}/{key}"}}}

    def test_upload_policy_is_exact_and_quota_commits_with_job(self):
        put(new_item(SUB, self.usage_key, aiJobCount=Decimal(29)))
        data = {"type": "receipt", "contentType": "image/png", "sizeBytes": 4313, "userId": OTHER}
        request = event("POST", "/upload-url", data)
        form = payload(generate_upload_url.lambda_handler_v5(request, None), 201)
        self.assertEqual(form["expiresIn"], 300)
        self.assertEqual(form["s3Key"], f"receipts/{SUB}/{form['jobId']}.jpg")
        policy = json.loads(base64.b64decode(form["fields"]["policy"]))
        self.assertIn({"key": form["s3Key"]}, policy["conditions"])
        self.assertIn({"Content-Type": "image/png"}, policy["conditions"])
        self.assertIn(["content-length-range", 1, 4313], policy["conditions"])
        self.assertEqual(form["fields"]["Content-Type"], "image/png")
        self.assertEqual(get_job(SUB, form["jobId"])["status"], "AWAITING_UPLOAD")
        self.assertIsNone(get_job(OTHER, form["jobId"]))
        denied = payload(generate_upload_url.lambda_handler_v5(request, None), 429)
        self.assertEqual(denied["error"]["code"], "QUOTA_EXCEEDED")
        self.assertEqual(get(SUB, self.usage_key)["aiJobCount"], 30)
        self.assertEqual(len(list(query(SUB, prefix="JOB#"))), 1)

    def test_invalid_upload_size_type_and_auth_do_not_create_job(self):
        cases = [("receipt", "image/jpeg", 5 * 1024 * 1024 + 1), ("voice", "audio/webm", 10 * 1024 * 1024 + 1),
                 ("voice", "audio/ogg", 5), ("receipt", "image/jpeg", True)]
        for kind, mime, size in cases:
            request = event("POST", "/upload-url", {"type": kind, "contentType": mime, "sizeBytes": size})
            self.assertEqual(payload(generate_upload_url.lambda_handler_v5(request, None), 400)["error"]["code"],
                             "VALIDATION_ERROR")
        request["requestContext"] = {}
        self.assertEqual(payload(generate_upload_url.lambda_handler_v5(request, None), 401)["error"]["code"],
                         "UNAUTHORIZED")
        self.assertIsNone(get(SUB, self.usage_key))

    def test_receipt_event_only_claims_from_correct_bucket_and_status(self):
        job_id, key = self._media_job("RECEIPT")
        textract = Mock()
        textract.analyze_expense.return_value = {"ExpenseDocuments": [{"SummaryFields": [
            {"Type": {"Text": "TOTAL"}, "ValueDetection": {"Text": "20.000đ"}}
        ]}]}
        with patch.object(receipt_processor, "client", return_value=textract), \
                patch.object(receipt_processor, "parse_expenses", return_value=_DRAFT) as parse:
            receipt_processor.lambda_handler(self._s3_event(key, "wrong-bucket"), None)
            receipt_processor.lambda_handler(self._s3_event(key.replace(SUB, OTHER)), None)
            self.assertEqual(get_job(SUB, job_id)["status"], "AWAITING_UPLOAD")
            receipt_processor.lambda_handler(self._s3_event(key), None)
            receipt_processor.lambda_handler(self._s3_event(key), None)
            textract.analyze_expense.assert_called_once_with(Document={"S3Object": {"Bucket": BUCKET, "Name": key}})
            self.assertEqual(parse.call_args.args[:2], ("RECEIPT", {"TOTAL": "20.000đ", "LineItems": []}))
            parse.assert_called_once()
        self.assertEqual(get_job(SUB, job_id)["draft"], _DRAFT)
        self.assertEqual(get_job(SUB, job_id)["status"], "PREVIEW")
        self.assertEqual(list(query(SUB, prefix="EXPENSE#")), [])

    def test_receipt_parse_error_sets_failed_without_raw_input(self):
        job_id, key = self._media_job("RECEIPT")
        textract = Mock()
        textract.analyze_expense.return_value = {"ExpenseDocuments": [{}]}
        with patch.object(receipt_processor, "client", return_value=textract), \
                patch.object(receipt_processor, "parse_expenses", side_effect=InvalidExtraction("AI_PARSE_ERROR")):
            receipt_processor.lambda_handler(self._s3_event(key), None)
        job = get_job(SUB, job_id)
        self.assertEqual((job["status"], job["error"]), ("FAILED", "AI_PARSE_ERROR"))
        self.assertNotIn("draft", job)

    def test_transcribe_start_dedupes_s3_event_and_targets_output(self):
        job_id, key = self._media_job("VOICE")
        service = Mock()
        with patch.object(start_transcribe, "client", return_value=service):
            start_transcribe.lambda_handler(self._s3_event(key), None)
            start_transcribe.lambda_handler(self._s3_event(key), None)
        service.start_transcription_job.assert_called_once_with(
            TranscriptionJobName=f"fm__{job_id}", LanguageCode="vi-VN", MediaFormat="webm",
            Media={"MediaFileUri": f"s3://{BUCKET}/{key}"}, OutputBucketName=BUCKET,
            OutputKey=f"transcripts/{job_id}.json",
        )
        job = get_job(SUB, job_id)
        self.assertEqual((job["status"], job["transcribeJobName"]), ("PROCESSING", f"fm__{job_id}"))

    def test_transcript_owner_uses_provider_job_and_completes_only_once(self):
        job_id, key = self._media_job("VOICE", processing=True)
        transcribe, s3 = Mock(), Mock()
        transcribe.get_transcription_job.side_effect = [
            self._provider_job(job_id, key, "COMPLETED", bucket="other"),
            self._provider_job(job_id, key.replace(SUB, OTHER), "COMPLETED"),
            self._provider_job(job_id, key, "COMPLETED"),
            self._provider_job(job_id, key, "COMPLETED"),
        ]
        stream = io.BytesIO(json.dumps({"results": {"transcripts": [{"transcript": "Bánh mì 20k"}]}}).encode())
        s3.get_object.return_value = {"Body": stream}
        record = self._transcribe_event(job_id, "COMPLETED")
        with patch.object(process_transcript, "client", side_effect={"transcribe": transcribe, "s3": s3}.__getitem__), \
                patch.object(process_transcript, "parse_expenses", return_value=_DRAFT) as parse:
            process_transcript.lambda_handler(record, None)
            process_transcript.lambda_handler(record, None)
            s3.get_object.assert_not_called()
            process_transcript.lambda_handler(record, None)
            process_transcript.lambda_handler(record, None)
            parse.assert_called_once()
            self.assertEqual(parse.call_args.args[:2], ("VOICE", "Bánh mì 20k"))
        self.assertTrue(stream.closed)
        s3.get_object.assert_called_once_with(Bucket=BUCKET, Key=f"transcripts/{job_id}.json")
        self.assertEqual(get_job(SUB, job_id)["status"], "PREVIEW")
        self.assertEqual(get_job(SUB, job_id)["draft"], _DRAFT)
        self.assertIsNone(get_job(OTHER, job_id))

    def test_transcribe_failed_event_uses_verified_owner(self):
        job_id, key = self._media_job("VOICE", processing=True)
        transcribe = Mock()
        transcribe.get_transcription_job.return_value = self._provider_job(job_id, key, "FAILED")
        record = self._transcribe_event(job_id, "FAILED")
        with patch.object(process_transcript, "client", return_value=transcribe) as clients:
            process_transcript.failed_handler(record, None)
        clients.assert_called_once_with("transcribe")
        self.assertEqual(get_job(SUB, job_id)["status"], "FAILED")

    def test_text_concurrent_replays_use_one_quota_and_one_bedrock_call(self):
        start, release = Event(), Event()
        put(new_item(SUB, self.usage_key, aiJobCount=Decimal(29)))
        request = event("POST", "/expenses/text", {"text": "Bánh mì 20k"}, headers={"iDeMpOtEnCy-KeY": "same"})

        def parse(*_):
            start.set()
            if not release.wait(10):
                raise TimeoutError("Timed out waiting for duplicate")
            return _DRAFT

        with patch.object(text_expense, "parse_expenses", side_effect=parse) as bedrock:
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(text_expense.lambda_handler_v5, request, None)
                try:
                    self.assertTrue(start.wait(10))
                    busy = payload(text_expense.lambda_handler_v5(request, None), 409)
                    self.assertEqual(busy["error"]["code"], "CONFLICT")
                finally:
                    release.set()
                preview = payload(first.result(), 201)
            self.assertEqual(payload(text_expense.lambda_handler_v5(request, None), 201), preview)
            request["headers"] = {"Idempotency-Key": "over-quota"}
            self.assertEqual(payload(text_expense.lambda_handler_v5(request, None), 429)["error"]["code"],
                             "QUOTA_EXCEEDED")
            bedrock.assert_called_once()
        self.assertEqual(preview["status"], "PREVIEW")
        self.assertEqual(get(SUB, self.usage_key)["aiJobCount"], 30)
        self.assertEqual(len(list(query(SUB, prefix="JOB#"))), 1)
        self.assertEqual(len(list(query(SUB, prefix="DEDUPE#"))), 1)
        self.assertEqual(list(query(SUB, prefix="EXPENSE#")), [])

    def test_text_parse_failure_is_persisted_once(self):
        request = event("POST", "/expenses/text", {"text": "Bánh mì 20k"}, headers={"Idempotency-Key": "invalid-ai"})
        with patch.object(text_expense, "parse_expenses", side_effect=InvalidExtraction("AI_PARSE_ERROR")) as parse:
            payload(text_expense.lambda_handler_v5(request, None), 500)
            payload(text_expense.lambda_handler_v5(request, None), 500)
            parse.assert_called_once()
        job, = query(SUB, prefix="JOB#")
        self.assertEqual((job["status"], job["error"]), ("FAILED", "AI_PARSE_ERROR"))
        self.assertEqual(get(SUB, self.usage_key)["aiJobCount"], 1)
