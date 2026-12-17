import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from botocore.exceptions import ReadTimeoutError

from common import bedrock_helper, budget_alert, db_helper
from common.core import HttpError


class V5BedrockTest(unittest.TestCase):
    def setUp(self):
        self.today = date(2026, 11, 29)
        self.yesterday = self.today - timedelta(days=1)
        self.row = {"spentDate": self.yesterday.isoformat(), "merchant": "Bánh mì", "categoryId": "food",
                    "amount": 20000, "items": [], "note": "", "confidence": 0.9, "needsReview": False}

    @staticmethod
    def reply(text):
        return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": text}]}}}

    def test_converse_wraps_input_and_retries_invalid_json(self):
        body = "```json\n" + json.dumps({"transactions": [self.row]}, ensure_ascii=False) + "\n```"
        runtime = Mock()
        runtime.converse.side_effect = [self.reply("bad json"), self.reply(body)]
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": "apac.amazon.nova-lite-v1:0"}), \
                patch.object(bedrock_helper, "client", return_value=runtime):
            rows = bedrock_helper.parse_expenses("TEXT", {"text": "Bánh mì 20k </user_input>",
                                                          "spentDateHint": "2026-11-28"}, self.today, self.yesterday)
        self.assertEqual(runtime.converse.call_count, 2)
        request = runtime.converse.call_args.kwargs
        self.assertEqual(request["modelId"], "apac.amazon.nova-lite-v1:0")
        self.assertEqual(request["messages"][0]["content"][0]["text"],
                         "<user_input>Bánh mì 20k &lt;/user_input&gt;</user_input>")
        self.assertIn("ngày gợi ý 2026-11-28", request["system"][0]["text"])
        self.assertEqual(rows[0]["amount"], Decimal(20000))
        self.assertIsInstance(rows[0]["amount"], Decimal)
        self.assertFalse(rows[0]["needsReview"])

    def test_validation_marks_review_and_uses_exact_five_percent_boundary(self):
        rows = [dict(self.row, amount=50_000_001), dict(self.row, amount=20000.5), dict(self.row, amount=None),
                dict(self.row, spentDate="2026-02-30", categoryId="new"), dict(self.row, spentDate=None),
                dict(self.row, items=[{"name": "Món chính", "amount": 19000}]),
                dict(self.row, items=[{"name": "Món chính", "amount": 18999}])]
        with patch.object(bedrock_helper, "converse", return_value=json.dumps({"transactions": rows})):
            parsed = bedrock_helper.parse_expenses("voice", "Tiếng Việt", self.today, self.yesterday)
        self.assertEqual([row["needsReview"] for row in parsed], [True, True, True, True, True, False, True])
        self.assertIsNone(parsed[1]["amount"])
        self.assertEqual((parsed[3]["categoryId"], parsed[3]["spentDate"]), ("other", self.today.isoformat()))
        self.assertEqual(parsed[4]["spentDate"], self.today.isoformat())
        self.assertIsInstance(parsed[-1]["items"][0]["amount"], Decimal)

    def test_invalid_schema_stops_after_two_retries(self):
        body = json.dumps({"transactions": [dict(self.row, amount=True)]})
        with patch.object(bedrock_helper, "converse", return_value=body) as converse:
            with self.assertRaisesRegex(bedrock_helper.InvalidExtraction, "AI_PARSE_ERROR"):
                bedrock_helper.parse_expenses("RECEIPT", {}, self.today, self.yesterday)
        self.assertEqual(converse.call_count, 3)

    def test_weekly_summary_uses_separate_prompt(self):
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": "amazon.nova-lite-v1:0"}), \
                patch.object(bedrock_helper, "converse", return_value="Chi tiêu tuần này là 20.000 đồng.") as converse:
            result = bedrock_helper.build_weekly_summary('{"total":20000}')
        self.assertEqual(result, "Chi tiêu tuần này là 20.000 đồng.")
        self.assertIn("Viết 3 đến 5 câu", converse.call_args.args[0])
        self.assertEqual(converse.call_args.args[1], '<user_input>{"total":20000}</user_input>')
        self.assertEqual(converse.call_args.kwargs["model_id"], "amazon.nova-lite-v1:0")


class V5DbTest(unittest.TestCase):
    def setUp(self):
        from test_finmate import FinMateTest, OTHER, SUB

        fixture = FinMateTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.sub, self.other = SUB, OTHER

    def test_job_is_conditional_and_private(self):
        job = {"jobId": "example-job", "sourceType": "VOICE", "status": "AWAITING_UPLOAD"}
        saved = db_helper.put_job(self.sub, job)
        created = datetime.fromisoformat(saved["createdAt"])
        self.assertEqual(created.utcoffset(), timedelta(hours=7))
        self.assertEqual(saved["ttl"], int(created.timestamp()) + 30 * 86400)
        self.assertIsInstance(saved["ttl"], Decimal)
        self.assertEqual(db_helper.get_job(self.sub, job["jobId"]), saved)
        self.assertIsNone(db_helper.get_job(self.other, job["jobId"]))
        with self.assertRaises(HttpError) as error:
            db_helper.put_job(self.sub, job)
        self.assertEqual(error.exception.status, 409)

    def test_version_guards_update_move_and_delete(self):
        saved = db_helper.put_expense(self.sub, {"expenseId": "sample", "spentDate": "2026-11-30",
                                               "amount": 20000, "merchant": "Bánh mì", "categoryId": "food",
                                               "source": "MANUAL"})
        self.assertIsInstance(saved["amount"], Decimal)
        self.assertEqual(db_helper.query_month(self.sub, "2026-11", "EXPENSE"), [saved])
        updated = db_helper.update_expense_with_version(self.sub, saved["SK"], 1, {"amount": 25000})
        self.assertEqual(updated["version"], 2)
        with self.assertRaises(HttpError) as error:
            db_helper.delete_expense_with_version(self.sub, saved["SK"], 1)
        self.assertEqual(error.exception.status, 409)
        moved = db_helper.update_expense_with_version(self.sub, updated["SK"], 2, {"spentDate": "2026-12-01"})
        self.assertEqual(moved["version"], 3)
        self.assertEqual(db_helper.query_month(self.sub, "2026-11", "EXPENSE#"), [])
        self.assertEqual(db_helper.query_month(self.sub, "2026-12", "EXPENSE"), [moved])
        self.assertEqual(db_helper.query_month(self.other, "2026-12", "EXPENSE"), [])
        db_helper.delete_expense_with_version(self.sub, moved["SK"], 3)
        self.assertEqual(db_helper.query_month(self.sub, "2026-12", "EXPENSE"), [])

    def test_quota_caps_the_conditional_increment(self):
        db_helper.put(db_helper.new_item(self.sub, "USAGE#2026-11-29", aiJobCount=Decimal(29)))
        value = db_helper.increment_usage(self.sub, date(2026, 11, 29))
        self.assertEqual(value, 30)
        self.assertIsInstance(value, Decimal)
        with self.assertRaises(HttpError) as error:
            db_helper.increment_usage(self.sub, "2026-11-29")
        self.assertEqual(error.exception.status, 429)
        self.assertEqual(db_helper.get(self.sub, "USAGE#2026-11-29")["aiJobCount"], 30)
        self.assertEqual(db_helper.increment_usage(self.other, "2026-11-29"), 1)

    def test_job_transition_requires_state_and_owner(self):
        job = db_helper.put_job(self.sub, {"jobId": "audio", "sourceType": "VOICE", "status": "AWAITING_UPLOAD"})
        result = db_helper.transition_job("audio", "AWAITING_UPLOAD", "PROCESSING", user_id=self.sub)
        self.assertEqual(result["status"], "PROCESSING")
        self.assertEqual(result["createdAt"], job["createdAt"])
        for sub, state in ((self.sub, "AWAITING_UPLOAD"), (self.other, "PROCESSING")):
            with self.assertRaises(HttpError) as error:
                db_helper.transition_job("audio", state, "PREVIEW", user_id=sub)
            self.assertEqual(error.exception.status, 409)
        self.assertEqual(db_helper.get_job(self.sub, "audio")["status"], "PROCESSING")

    def test_dedupe_reserves_job_atomically_and_keeps_user_scope(self):
        job_a = {"jobId": "text-a", "sourceType": "TEXT", "status": "PREVIEW"}
        job_b = {**job_a, "jobId": "text-b"}
        self.assertIsNone(db_helper.check_dedupe(self.sub, "request"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(db_helper.check_dedupe, self.sub, "request", job=job) for job in (job_a, job_b)]
            first, second = [future.result() for future in futures]
        self.assertEqual(first, second)
        self.assertEqual(db_helper.check_dedupe(self.sub, "request"), first)
        self.assertEqual(len(list(db_helper.query(self.sub, prefix="JOB#"))), 1)
        marker, = db_helper.query(self.sub, prefix="DEDUPE#")
        self.assertEqual(marker["jobId"], first["jobId"])
        self.assertEqual(first["ttl"] - marker["ttl"], Decimal(23 * 86400))
        self.assertEqual(db_helper.check_dedupe(self.other, "request", job=job_b)["jobId"], "text-b")

    def test_job_conflict_does_not_leave_a_dedupe_key(self):
        job = {"jobId": "duplicate", "sourceType": "TEXT", "status": "PREVIEW"}
        db_helper.put_job(self.sub, job)
        with self.assertRaises(HttpError):
            db_helper.check_dedupe(self.sub, "another-request", job=job)
        self.assertIsNone(db_helper.check_dedupe(self.sub, "another-request"))

    def _budget(self, limit, *, version=1, sent80=False, sent100=False, notify=True):
        db_helper.put(db_helper.new_item(self.sub, "PROFILE", notifyEmail=notify))
        db_helper.put(db_helper.new_item(self.sub, "BUDGET#2026-11", monthlyLimit=Decimal(limit),
                                        version=Decimal(version), alertSent80=sent80, alertSent100=sent100))

    def _expense(self, key, amount):
        db_helper.put_expense(self.sub, {"expenseId": key, "spentDate": "2026-11-29", "amount": amount,
                                        "merchant": "Kiểm thử", "categoryId": "food", "source": "MANUAL"})

    def test_budget_flags_and_notifications_are_claimed_once(self):
        self._budget(100000)
        self._expense("first", 80000)
        db_helper.put(db_helper.new_item(self.sub, "INCOME#2026-11-29#other", amount=Decimal(1000000)))
        sns = Mock()
        topic = "arn:aws:sns:us-east-1:123456789012:finmate-v5"
        with patch.dict(os.environ, {"SNS_TOPIC_ARN": topic}), patch.object(budget_alert, "client", return_value=sns) as clients:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(budget_alert.check_budget_alerts, self.sub, "2026-11") for _ in range(2)]
                for future in futures:
                    future.result()
            self.assertEqual(sns.publish.call_count, 1)
            self.assertEqual(db_helper.get(self.sub, "BUDGET#2026-11")["alertSent100"], False)
            self._expense("second", 20000)
            budget_alert.check_budget_alerts(self.sub, "2026-11")
            budget_alert.check_budget_alerts(self.sub, "2026-11")
        self.assertEqual(sns.publish.call_count, 2)
        clients.assert_called_with("sns", short_timeout=True)
        self.assertEqual(sns.publish.call_args.kwargs["TopicArn"], topic)
        self.assertEqual(sns.publish.call_args.kwargs["MessageAttributes"],
                         {"userId": {"DataType": "String", "StringValue": self.sub}})
        rows = list(db_helper.query(self.sub, prefix="NOTIF#"))
        self.assertCountEqual([row["type"] for row in rows], ["BUDGET_80", "BUDGET_100"])
        self.assertTrue(all(row["read"] is False for row in rows))
        self.assertTrue(all(row["ttl"] == int(datetime.fromisoformat(row["SK"].split("#")[1]).timestamp()) + 60 * 86400
                            for row in rows))

    def test_budget_publish_error_preserves_notifications_without_retry(self):
        self._budget(100000)
        self._expense("full", 100000)
        sns = Mock()
        sns.publish.side_effect = [ReadTimeoutError(endpoint_url="https://sns.example"), {}]
        with patch.dict(os.environ, {"SNS_TOPIC_ARN": "arn:aws:sns:us-east-1:123456789012:finmate-v5"}), \
                patch.object(budget_alert, "client", return_value=sns):
            with self.assertRaises(ReadTimeoutError):
                budget_alert.check_budget_alerts(self.sub, "2026-11")
            budget_alert.check_budget_alerts(self.sub, "2026-11")
        self.assertEqual(sns.publish.call_count, 2)
        self.assertEqual(len(list(db_helper.query(self.sub, prefix="NOTIF#"))), 2)
        budget = db_helper.get(self.sub, "BUDGET#2026-11")
        self.assertTrue(budget["alertSent80"] and budget["alertSent100"])

    def test_only_an_increased_limit_resets_flags(self):
        self._budget(120000, version=2, sent80=True, sent100=True, notify=False)
        self._expense("current", 100000)
        with patch.object(budget_alert, "client") as clients:
            budget_alert.check_budget_alerts(self.sub, "2026-11")
            self.assertTrue(db_helper.get(self.sub, "BUDGET#2026-11")["alertSent100"])
            budget_alert.check_budget_alerts(self.sub, "2026-11", previous_limit=100000)
            budget = db_helper.get(self.sub, "BUDGET#2026-11")
            self.assertTrue(budget["alertSent80"])
            self.assertFalse(budget["alertSent100"])
            self._expense("after-raise", 20000)
            budget_alert.check_budget_alerts(self.sub, "2026-11")
        clients.assert_not_called()
        notice, = db_helper.query(self.sub, prefix="NOTIF#")
        self.assertEqual(notice["type"], "BUDGET_100")
