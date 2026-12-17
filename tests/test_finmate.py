import importlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import RLock
from urllib.parse import quote
from unittest.mock import Mock, patch

import boto3
from botocore.exceptions import ReadTimeoutError
from moto import mock_aws
from moto.dynamodb.models import DynamoDBBackend

from common.core import VN, client
SUB = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
EMAIL = "fixture@example.com"
PERIOD = datetime.now(VN).strftime("%Y-%m")
TABLE = "FinMateStudentExpenses"
BUCKET = "finmate-test-storage"
TEXT = "Ăn trưa cơm tấm 35k, gửi xe 5k"
ROWS_JSON = '[{"merchant":"Cơm tấm","category":"Ăn uống","total_amount":35000},{"merchant":"Gửi xe","category":"Di chuyển","total_amount":5000}]'
RECEIPT_ROW = [{"merchant": "Campus Shop", "category": "Ăn uống", "totalAmount": 150000, "items": []}]
PREFIX = "finmate__finmate-ai__"


def event(method, path, data=None, sub=SUB, **extra):
    return {
        "httpMethod": method, "resource": path, "body": json.dumps(data) if data is not None else None,
        "requestContext": {"requestId": method + "-fixture", "authorizer": {"claims": {
            "sub": sub, "token_use": "id", "email": EMAIL, "email_verified": "true",
        }}},
        **extra,
    }


def payload(result, status=200):
    assert status == result["statusCode"], result
    return json.loads(result["body"])


class FinMateTest(unittest.TestCase):
    def setUp(self):
        self.mock = mock_aws()
        self.mock.start()
        self.addCleanup(self.mock.stop)
        # Moto applies the operations of a transaction one by one before rolling back on failure.
        # Serialize its writes and reads so threads cannot observe a partially applied transaction.
        lock = RLock()

        def serialized(method):
            def call(*args, **kwargs):
                with lock:
                    return method(*args, **kwargs)
            return call

        for name in ("get_item", "query", "transact_write_items"):
            guard = patch.object(DynamoDBBackend, name, serialized(getattr(DynamoDBBackend, name)))
            guard.start()
            self.addCleanup(guard.stop)
        self.env = patch.dict(os.environ, {
            "AWS_DEFAULT_REGION": "us-east-1", "TABLE_NAME": TABLE, "BUCKET_NAME": BUCKET,
            "BEDROCK_MODEL_ID": "amazon.nova-lite-v1:0", "TOPIC_PREFIX": "finmate-ai-user-",
            "TRANSCRIBE_PREFIX": PREFIX,
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        client.cache_clear()
        self.addCleanup(client.cache_clear)
        ddb = boto3.client("dynamodb")
        ddb.create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK", "noticeQueue")]
            + [{"AttributeName": "queuedAt", "AttributeType": "N"}],
            GlobalSecondaryIndexes=[{
                "IndexName": "PendingNotices", "Projection": {"ProjectionType": "KEYS_ONLY"},
                "KeySchema": [{"AttributeName": "noticeQueue", "KeyType": "HASH"},
                              {"AttributeName": "queuedAt", "KeyType": "RANGE"}],
            }],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        )

