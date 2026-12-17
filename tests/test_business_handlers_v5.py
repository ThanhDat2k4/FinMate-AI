import csv
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from unittest.mock import Mock, patch
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

from botocore.exceptions import ClientError, ReadTimeoutError

from common import db_helper
from common.core import client
from handlers import account_delete, budget_income_category, expense_crud, jobs, me, notifications
from handlers import summary_export, weekly_advisor
from test_finmate import BUCKET, EMAIL, OTHER, SUB, event, payload


class V5BusinessTest(unittest.TestCase):
    def setUp(self):
        from test_finmate import FinMateTest

        fixture = FinMateTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

    def request(self, handler, method, resource, *, data=None, sub=SUB, path=None, params=None, status=200):
        return payload(handler(event(method, resource, data, sub=sub, pathParameters=path,
                                     queryStringParameters=params), None), status)

    def expense(self, day="2026-11-04", amount=12000, category="food", merchant="Bánh mì", sub=SUB):
        return self.request(expense_crud.lambda_handler_v5, "POST", "/expenses", status=201, sub=sub,
                            data={"spentDate": day, "merchant": merchant, "amount": amount,
                                  "categoryId": category})["expense"]

    def category(self, name="Đi lại riêng"):
        return self.request(budget_income_category.lambda_handler, "POST", "/categories",
                            data={"name": name}, status=201)["category"]["id"]

    def test_v5_health_does_not_require_cognito(self):
        request = {"httpMethod": "GET", "resource": "/health"}
        self.assertEqual(payload(expense_crud.lambda_handler_v5(request, None)), {"status": "ok"})
        request["resource"] = "/expenses"
        payload(expense_crud.lambda_handler_v5(request, None), 401)

    def test_confirm_job_once_and_check_owner(self):
        self.request(budget_income_category.lambda_handler, "PUT", "/budget",
                     data={"month": "2026-11", "monthlyLimit": 25000})
        job_id = str(uuid4())
        db_helper.put_job(SUB, {"jobId": job_id, "sourceType": "TEXT", "status": "PREVIEW", "draft": []})
        path = {"jobId": job_id}
        self.request(jobs.lambda_handler, "GET", "/jobs/{jobId}", sub=OTHER, path=path, status=404)
        rows = [{"spentDate": "2026-11-18", "merchant": label, "categoryId": category, "amount": amount}
                for label, category, amount in (("Bánh mì", "food", 12000), ("Gửi xe", "transport", 8000))]
        request = event("POST", "/jobs/{jobId}/confirm", {"transactions": rows}, pathParameters=path)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(lambda _: jobs.lambda_handler(request, None), range(2))
        self.assertEqual(sorted([first["statusCode"], second["statusCode"]]), [201, 409])
        self.assertEqual(sum(x["amount"] for x in db_helper.query_month(SUB, "2026-11", "EXPENSE")), 20000)
        self.assertEqual(db_helper.get_job(SUB, job_id)["status"], "CONFIRMED")
        self.assertEqual([row["type"] for row in db_helper.query(SUB, prefix="NOTIF#")], ["BUDGET_80"])
        self.request(jobs.lambda_handler, "POST", "/jobs/{jobId}/discard", path=path, status=409)
        discarded = str(uuid4())
        db_helper.put_job(SUB, {"jobId": discarded, "sourceType": "VOICE", "status": "PREVIEW", "draft": []})
        result = self.request(jobs.lambda_handler, "POST", "/jobs/{jobId}/discard", path={"jobId": discarded})
        self.assertEqual(result["status"], "DISCARDED")

    def test_expense_filter_cursor_move_stale_delete_and_media(self):
        handler = expense_crud.lambda_handler_v5
        first = self.expense(day="2026-11-05", merchant="Café sữa")
        self.expense(day="2026-11-04", amount=8000, merchant="Café đá")
        self.expense(day="2026-11-04", amount=5000, category="transport", merchant="Gửi xe")
        self.expense(sub=OTHER, amount=9500)
        params = {"month": "2026-11", "categoryId": "food", "source": "MANUAL", "q": "CAFÉ", "limit": "1"}
        page = self.request(handler, "GET", "/expenses", params=params)
        self.assertEqual([x["merchant"] for x in page["items"]], ["Café sữa"])
        self.assertEqual(page["totalSpent"], 25000)
        more = {**params, "nextToken": page["nextToken"]}
        self.assertEqual(self.request(handler, "GET", "/expenses", params=more)["items"][0]["merchant"], "Café đá")
        self.request(handler, "GET", "/expenses", params=more, sub=OTHER, status=400)
        path = {"sk": quote(first["sk"], safe="")}
        update = {"spentDate": "2026-12-01", "version": 1}
        self.request(handler, "PATCH", "/expenses/{sk}", path=path, data=update, sub=OTHER, status=404)
        moved = self.request(handler, "PATCH", "/expenses/{sk}", path=path, data=update)["expense"]
        self.assertEqual((moved["monthKey"], moved["version"]), ("2026-12", 2))
        self.assertEqual(self.request(handler, "GET", "/expenses", params={"month": "2026-11"})["totalSpent"], 13000)
        self.assertEqual(self.request(handler, "GET", "/expenses", params={"month": "2026-12"})["totalSpent"], 12000)
        path = {"sk": quote(moved["sk"], safe="")}
        self.request(handler, "DELETE", "/expenses/{sk}", path=path, sub=OTHER, params={"version": "2"}, status=404)
        self.request(handler, "DELETE", "/expenses/{sk}", path=path, params={"version": "1"}, status=409)
        self.assertTrue(self.request(handler, "DELETE", "/expenses/{sk}", path=path,
                                     params={"version": "2"})["deleted"])
        attachment = db_helper.put_expense(SUB, {"spentDate": "2026-12-01", "amount": 3000,
                                                 "expenseId": str(uuid4()), "source": "RECEIPT_OCR",
                                                 "categoryId": "other", "merchant": "Ảnh", "s3Key": "receipts/sample"})
        self.request(handler, "DELETE", "/expenses/{sk}", path={"sk": attachment["SK"]},
                     params={"version": "1"}, status=409)
        self.assertIsNotNone(db_helper.get(SUB, attachment["SK"]))

    def test_two_edits_with_same_version_only_apply_one(self):
        expense = self.expense()

        def update(amount):
            request = event("PATCH", "/expenses/{sk}", {"version": 1, "amount": amount},
                            pathParameters={"sk": expense["sk"]})
            return expense_crud.lambda_handler_v5(request, None)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, (15000, 16000)))
        self.assertEqual(sorted(result["statusCode"] for result in results), [200, 409])
        current = db_helper.get(SUB, expense["sk"])
        self.assertIn(current["amount"], {15000, 16000})
        self.assertEqual(current["version"], 2)

    def test_budget_versions_income_and_summary_export(self):
        handler, period = budget_income_category.lambda_handler, "2026-11"
        params = {"month": period}
        self.assertEqual(self.request(handler, "GET", "/budget", params=params)["version"], 0)
        budget = {"month": period, "monthlyLimit": 100000, "categoryLimits": {"food": 50000}}
        self.assertEqual(self.request(handler, "PUT", "/budget", data=budget)["version"], 1)
        self.request(handler, "PUT", "/budget", data=budget, status=409)
        income = self.request(handler, "POST", "/income", status=201,
                              data={"amount": 200000, "incomeType": "ALLOWANCE", "spentDate": "2026-11-01"})["income"]
        self.assertEqual(income["version"], 1)
        self.expense(day="2026-10-01", amount=10000)
        self.expense(day="2026-11-04", amount=60000, merchant="=Học phí")
        self.expense(sub=OTHER, day="2026-11-04", amount=900, merchant="Nội dung cá nhân khác")
        self.assertEqual(self.request(handler, "GET", "/budget", params=params)["monthlyLimit"], 100000)
        self.assertEqual(self.request(handler, "GET", "/income", params=params)["totalIncome"], 200000)
        self.assertEqual(list(db_helper.query(SUB, prefix="NOTIF#")), [])
        with patch.object(summary_export, "clock",
                          return_value=datetime(2026, 11, 10, 9, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))):
            summary = self.request(summary_export.lambda_handler, "GET", "/summary", params=params)
        self.assertEqual(summary, {"balance": 140000, "avgDailySpent": 6000, "vsLastMonthPct": 500,
                                   "forecastMonthEnd": 180000, "forecastExceedDate": "2026-11-17"})
        result = summary_export.lambda_handler(event("GET", "/export", queryStringParameters=params), None)
        self.assertEqual(result["statusCode"], 200)
        self.assertTrue(result["body"].encode("utf-8").startswith(b"\xef\xbb\xbf"))
        self.assertIn("text/csv", result["headers"]["Content-Type"])
        data = list(csv.DictReader(io.StringIO(result["body"].removeprefix("\ufeff"))))
        self.assertEqual([(x["loai"], x["so_tien_vnd"]) for x in data], [("Chi", "60000"), ("Thu", "200000")])
        self.assertEqual(data[0]["ten_giao_dich"], "'=Học phí")
        self.assertNotIn("Nội dung cá nhân khác", result["body"])
        path = {"sk": quote(income["sk"], safe="")}
        self.request(handler, "DELETE", "/income/{sk}", path=path, params={"version": "2"}, status=409)
        self.request(handler, "DELETE", "/income/{sk}", path=path, params={"version": "1"}, sub=OTHER, status=404)
        self.request(handler, "DELETE", "/income/{sk}", path=path, params={"version": "1"})
        self.assertEqual(self.request(handler, "GET", "/income", params=params)["totalIncome"], 0)

    def test_category_delete_is_atomic_against_new_expense(self):
        handler = budget_income_category.lambda_handler
        source, target = self.category(), self.category("Mua sắm")
        row = self.expense(category=source)
        self.assertEqual(db_helper.get(SUB, f"CATEGORY#{source}")["version"], 2)
        path, data = {"id": source}, {"moveTo": target}
        self.request(handler, "DELETE", "/categories/{id}", path={"id": "food"}, data=data, status=400)
        real_commit = db_helper.commit

        def race(operations):
            self.expense(category=source, merchant="Giao dịch vừa thêm")
            return real_commit(operations)

        with patch.object(budget_income_category, "commit", side_effect=race):
            self.request(handler, "DELETE", "/categories/{id}", path=path, data=data, status=409)
        self.assertIsNotNone(db_helper.get(SUB, f"CATEGORY#{source}"))
        self.assertEqual(db_helper.get(SUB, row["sk"])["categoryId"], source)
        self.request(handler, "DELETE", "/categories/{id}", path=path, data=data)
        self.assertIsNone(db_helper.get(SUB, f"CATEGORY#{source}"))
        self.assertEqual(db_helper.get(SUB, row["sk"])["version"], 2)
        self.assertEqual({row["categoryId"] for row in db_helper.query_month(SUB, "2026-11", "EXPENSE")}, {target})

    def test_category_delete_detects_expense_moved_during_query(self):
        source = self.category()
        expense = self.expense(category=source)

        def move_during_query(sub, prefix):
            self.request(expense_crud.lambda_handler_v5, "PATCH", "/expenses/{sk}",
                         path={"sk": expense["sk"]}, data={"version": 1, "spentDate": "2026-12-01"})
            # A date change can move a sort key into a part of the query already read.
            return iter(())

        with patch.object(budget_income_category, "query", side_effect=move_during_query):
            self.request(budget_income_category.lambda_handler, "DELETE", "/categories/{id}",
                         path={"id": source}, data={"moveTo": "food"}, status=409)
        self.assertIsNotNone(db_helper.get(SUB, f"CATEGORY#{source}"))
        self.assertEqual(db_helper.query_month(SUB, "2026-12", "EXPENSE")[0]["categoryId"], source)

    def test_category_transaction_limit_keeps_records(self):
        source = self.category()
        for _ in range(100):
            self.expense(category=source)
        self.request(budget_income_category.lambda_handler, "DELETE", "/categories/{id}",
                     path={"id": source}, data={"moveTo": "food"}, status=409)
        self.assertEqual(sum(row["categoryId"] == source for row in db_helper.query_month(SUB, "2026-11", "EXPENSE")), 100)
        self.assertIsNotNone(db_helper.get(SUB, f"CATEGORY#{source}"))

    def test_category_oversize_validation_keeps_records(self):
        source = self.category()
        expense = self.expense(category=source)
        error = ClientError({
            "Error": {"Code": "TransactionCanceledException"},
            "CancellationReasons": [{"Code": "ValidationError", "Message": "Transaction size exceeds 4 MB"}],
        }, "TransactWriteItems")
        with patch.object(budget_income_category, "commit", side_effect=error):
            self.request(budget_income_category.lambda_handler, "DELETE", "/categories/{id}",
                         path={"id": source}, data={"moveTo": "food"}, status=409)
        self.assertEqual(db_helper.get(SUB, expense["sk"])["categoryId"], source)
        self.assertIsNotNone(db_helper.get(SUB, f"CATEGORY#{source}"))

    def test_profile_and_private_read_markers(self):
        sns = Mock()
        relay = lambda service: sns if service == "sns" else client(service)
        with patch.object(me, "client", side_effect=relay), patch.dict(os.environ, {"SNS_TOPIC_ARN": "budget-topic"}):
            profile = self.request(me.lambda_handler, "PUT", "/me",
                                   data={"weeklyReportEnabled": True, "notifyEmail": True, "displayName": "FinMate"})
            self.assertEqual(profile["email"], EMAIL)
            self.assertEqual(db_helper.get(SUB, "PROFILE")["GSI1PK"], "PROFILE")
            self.request(me.lambda_handler, "PUT", "/me", data={"notifyEmail": False, "weeklyReportEnabled": False})
            sns.subscribe.assert_called_once_with(TopicArn="budget-topic", Protocol="email", Endpoint=EMAIL,
                                                  Attributes={"FilterPolicy": json.dumps({"userId": [SUB]})})
            sns.unsubscribe.assert_not_called()
        self.assertNotIn("GSI1PK", db_helper.get(SUB, "PROFILE"))
        self.assertFalse(self.request(me.lambda_handler, "GET", "/me")["notifyEmail"])
        request = event("PUT", "/me", {"notifyEmail": True})
        request["requestContext"]["authorizer"]["claims"]["email_verified"] = "false"
        payload(me.lambda_handler(request, None), 400)

        for sub, key in ((SUB, "a"), (SUB, "b"), (OTHER, "c")):
            db_helper.put(db_helper.new_item(sub, f"NOTIF#{key}", type="BUDGET_80", message="Cảnh báo",
                                             read=False, ttl=Decimal("4102444800")))
        inbox = self.request(notifications.lambda_handler, "GET", "/notifications", params={"limit": "1"})
        self.assertEqual((inbox["unreadCount"], len(inbox["items"])), (2, 1))
        body = {"ids": ["NOTIF#a", "NOTIF#a", "NOTIF#c"]}
        self.assertEqual(self.request(notifications.lambda_handler, "POST", "/notifications/read", data=body)["updated"], 1)
        self.assertEqual(self.request(notifications.lambda_handler, "POST", "/notifications/read", data=body)["updated"], 0)
        self.assertFalse(db_helper.get(OTHER, "NOTIF#c")["read"])
        self.assertEqual(self.request(notifications.lambda_handler, "POST", "/notifications/read", data={})["updated"], 1)

    def test_weekly_report_uses_gsi_vietnam_time_and_publishes_once(self):
        table = "FinMateV5Weekly"
        client("dynamodb").create_table(
            TableName=table, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": name, "AttributeType": "S"} for name in ("PK", "SK", "GSI1PK", "GSI1SK")],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{"IndexName": "GSI1", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"},
                                                   {"AttributeName": "GSI1SK", "KeyType": "RANGE"}]}],
        )
        sns = Mock()
        sns.publish.side_effect = ReadTimeoutError(endpoint_url="https://example.com")

        def relay(service, **options):
            if service == "sns":
                self.assertTrue(options["short_timeout"])
                return sns
            return client(service, **options)

        with patch.dict(os.environ, {"TABLE_NAME": table, "SNS_TOPIC_ARN": "budget-topic"}), \
                patch.object(weekly_advisor, "client", side_effect=relay), \
                patch.object(weekly_advisor, "build_weekly_summary", return_value="Tuần này tổng chi 20.000 đồng.") as summarize:
            db_helper.put(db_helper.new_item(SUB, "PROFILE", GSI1PK="PROFILE", GSI1SK=SUB,
                                             weeklyReportEnabled=True, notifyEmail=True))
            db_helper.put(db_helper.new_item(OTHER, "PROFILE", GSI1PK="PROFILE", GSI1SK=OTHER,
                                             weeklyReportEnabled=False, notifyEmail=True))
            self.expense(day="2026-11-29", amount=12000)
            self.expense(day="2026-11-23", amount=8000)
            self.expense(day="2026-11-22", amount=3000)
            self.expense(day="2026-11-30", amount=5000)
            schedule = {"scheduledTime": "2026-11-29T13:00:00Z"}
            for _ in range(2):
                weekly_advisor.lambda_handler_v5(schedule, None)
            self.assertIsNotNone(db_helper.get(SUB, "REPORT#2026-11-23"))
            self.assertIsNone(db_helper.get(OTHER, "REPORT#2026-11-23"))
            self.assertEqual(len(list(db_helper.query(SUB, prefix="NOTIF#"))), 1)
        summarize.assert_called_once()
        totals = json.loads(summarize.call_args.args[0])
        self.assertEqual((totals["totalSpent"], totals["previousTotalSpent"], totals["daysWithExpenses"]),
                         (20000, 3000, 2))
        sns.publish.assert_called_once()
        self.assertEqual(sns.publish.call_args.kwargs["MessageAttributes"]["userId"]["StringValue"], SUB)

    def test_account_worker_batches_retries_and_preserves_other_user(self):
        db, s3 = client("dynamodb"), client("s3")
        s3.create_bucket(Bucket=BUCKET)
        for number in range(26):
            db_helper.put(db_helper.new_item(SUB, f"USAGE#{number}"))
        db_helper.put(db_helper.new_item(OTHER, "PROFILE"))
        voice_id = str(uuid4())
        db_helper.put_job(SUB, {"jobId": voice_id, "sourceType": "VOICE", "status": "PREVIEW", "draft": []})
        keys = [f"receipts/{SUB}/invoice.jpg", f"voices/{SUB}/audio.mp4", f"transcripts/{voice_id}.json",
                f"receipts/{OTHER}/invoice.jpg", f"voices/{OTHER}/audio.mp4"]
        for key in keys:
            s3.put_object(Bucket=BUCKET, Key=key, Body=b"fixture")
        aws_lambda, cognito = Mock(), Mock()
        aws_lambda.invoke.return_value = {"StatusCode": 202}
        services = {"lambda": aws_lambda, "cognito-idp": cognito, "dynamodb": db, "s3": s3}
        batch_write = db.batch_write_item
        attempts = []

        def retry(**kwargs):
            attempts.append(len(next(iter(kwargs["RequestItems"].values()))))
            return batch_write(**kwargs) if len(attempts) > 1 else {"UnprocessedItems": kwargs["RequestItems"]}

        with patch.dict(os.environ, {"AWS_LAMBDA_FUNCTION_NAME": "account-worker", "USER_POOL_ID": "local-pool"}), \
                patch.object(account_delete, "client", side_effect=services.__getitem__), \
                patch.object(db, "batch_write_item", side_effect=retry):
            self.request(account_delete.lambda_handler, "POST", "/account/delete", data={"confirm": "xoa"}, status=400)
            self.request(account_delete.lambda_handler, "POST", "/account/delete",
                         data={"confirm": "XOA", "userId": OTHER}, status=400)
            status = self.request(account_delete.lambda_handler, "POST", "/account/delete", data={"confirm": "XOA"},
                                  status=202)
            self.assertEqual(status["status"], "DELETING")
            self.assertEqual(cognito.admin_delete_user.call_count, 0)
            aws_lambda.invoke.assert_called_once()
            call = aws_lambda.invoke.call_args.kwargs
            self.assertEqual((call["FunctionName"], call["InvocationType"]), ("account-worker", "Event"))
            task = json.loads(call["Payload"])
            account_delete.lambda_handler(task, None)
        self.assertEqual(attempts, [25, 25, 2])
        self.assertEqual(list(db_helper.query(SUB, prefix="USAGE#")), [])
        self.assertIsNone(db_helper.get_job(SUB, voice_id))
        self.assertIsNotNone(db_helper.get(OTHER, "PROFILE"))
        self.assertEqual({obj["Key"] for obj in s3.list_objects_v2(Bucket=BUCKET)["Contents"]}, set(keys[3:]))
        cognito.admin_delete_user.assert_called_once_with(UserPoolId="local-pool", Username=SUB)
