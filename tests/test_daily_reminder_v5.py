from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from common import db_helper
from handlers import budget_income_category, daily_reminder, me, notifications
from test_finmate import OTHER, SUB, TABLE, event, payload
from test_v5_pytest import BILL, TOPIC, _expense, _freeze_db_time, storage

TODAY = datetime(2026, 12, 1, 21, tzinfo=ZoneInfo('Asia/Ho_Chi_Minh'))
MARKER = 'REMINDER#2026-12-01'
SCHEDULE = {'scheduledTime': '2026-12-01T14:00:00Z'}


@pytest.fixture
def reminder(storage, monkeypatch):
    db, _ = storage
    sns = Mock()
    monkeypatch.setattr(me, 'client', lambda service: {'sns': sns, 'dynamodb': db}[service])
    monkeypatch.setattr(daily_reminder, 'client', lambda service, **opts: {'sns': sns, 'dynamodb': db}[service])
    monkeypatch.setattr(daily_reminder, 'clock', lambda: TODAY)
    monkeypatch.setattr(notifications, 'clock', lambda: TODAY)
    return db, sns


def _profile(sub=SUB, status=200, **settings):
    method = 'PUT' if settings else 'GET'
    return payload(me.lambda_handler(event(method, '/me', settings, sub=sub), None), status)


def _run():
    return daily_reminder.lambda_handler(SCHEDULE, None)['reminded']


def _messages(sub=SUB):
    return payload(notifications.lambda_handler(event('GET', '/notifications', sub=sub), None))['items']


def _index(db):
    result = db.query(TableName=TABLE, IndexName='GSI2', KeyConditionExpression='GSI2PK = :group',
                      ExpressionAttributeValues=db_helper.pack({':group': 'REMINDER'}))
    return [db_helper.unpack(item) for item in result['Items']]


def test_d1_scheduled_reminder_reaches_inbox_and_index_projects_keys(reminder):
    db, sns = reminder
    assert _profile()['dailyReminderEnabled'] is False
    assert _profile(dailyReminderEnabled=True)['dailyReminderEnabled'] is True
    assert _index(db) == [{'PK': f'USER#{SUB}', 'SK': 'PROFILE', 'GSI2PK': 'REMINDER', 'GSI2SK': f'USER#{SUB}'}]
    # Khoản chi từ ngày trước vẫn cho phép nhắc hôm nay.
    _expense({**BILL, 'spentDate': '2026-11-30'})
    assert _run() == 1
    message, = _messages()
    assert (message['type'], message['read']) == ('DAILY_REMINDER', False)
    prefix, timestamp, identifier = message['id'].split('#')
    assert prefix == 'NOTIF' and datetime.fromisoformat(timestamp) == TODAY and UUID(identifier).version == 4
    assert message['message'] == 'Hôm nay bạn chưa ghi chi tiêu nào. Ghi nhanh một khoản để không quên nhé.'
    marker = db_helper.get(SUB, MARKER)
    assert datetime.fromisoformat(marker['sentAt']) == TODAY
    assert marker['ttl'] == Decimal(int((TODAY + timedelta(days=7)).timestamp()))
    sns.publish.assert_not_called()


@pytest.mark.parametrize('kind', ['expense', 'income'])
def test_d2_transaction_at_0030_vietnam_suppresses_reminder(reminder, monkeypatch, kind):
    _profile(dailyReminderEnabled=True)
    instant = datetime(2026, 11, 30, 17, 30, tzinfo=UTC)
    if kind == 'expense':
        _freeze_db_time(monkeypatch, instant)
        item = _expense({key: value for key, value in BILL.items() if key != 'spentDate'})
    else:
        monkeypatch.setattr(budget_income_category, 'clock', lambda: instant.astimezone(TODAY.tzinfo))
        result = budget_income_category.lambda_handler(event('POST', '/income', {'amount': 9000, 'incomeType': 'SALARY'}), None)
        item = payload(result, 201)['income']
    assert item['spentDate'] == '2026-12-01'
    assert _run() == 0
    assert db_helper.get(SUB, MARKER) is None
    assert not _messages()


def test_d3_repeated_runs_and_racing_marker_do_not_duplicate(reminder, monkeypatch):
    _, sns = reminder
    _profile(dailyReminderEnabled=True, notifyEmail=True)
    assert _run() == 1
    assert _run() == 0
    real_get = daily_reminder.get
    checks = []

    def simultaneous_read(sub, sk):
        if sk == MARKER:
            checks.append(sk)
            if len(checks) == 1:
                return None  # Lượt thứ hai vừa đọc trước khi lượt thắng commit.
        return real_get(sub, sk)

    monkeypatch.setattr(daily_reminder, 'get', simultaneous_read)
    assert _run() == 0
    assert len(checks) == 2
    assert len(_messages()) == 1
    sns.publish.assert_called_once()


def test_d4_disabling_removes_both_keys_and_legacy_profile_defaults_false(reminder):
    db, sns = reminder
    db_helper.put(db_helper.new_item(SUB, 'PROFILE', displayName='Hồ sơ trước v5.1'))
    assert _profile()['dailyReminderEnabled'] is False
    assert _profile(status=400, dailyReminderEnabled='true')['error']['code'] == 'VALIDATION_ERROR'
    _profile(dailyReminderEnabled=True, weeklyReportEnabled=True)
    assert _profile(displayName='Đã sửa')['dailyReminderEnabled'] is True
    assert len(_index(db)) == 1
    assert _profile(dailyReminderEnabled=False)['dailyReminderEnabled'] is False
    saved = db_helper.get(SUB, 'PROFILE')
    assert 'GSI2PK' not in saved and 'GSI2SK' not in saved
    assert saved['GSI1PK'] == 'PROFILE' and saved['displayName'] == 'Đã sửa'
    assert not _index(db)
    assert _run() == 0
    sns.publish.assert_not_called()


def test_d5_email_filters_subject_and_other_user_only_gets_in_app(reminder):
    _, sns = reminder
    _profile(dailyReminderEnabled=True, notifyEmail=True)
    _profile(OTHER, dailyReminderEnabled=True)
    assert _run() == 2
    assert len(_messages()) == len(_messages(OTHER)) == 1
    sns.publish.assert_called_once()
    sent = sns.publish.call_args.kwargs
    assert sent['TopicArn'] == TOPIC
    assert sent['Subject'] == 'FinMate AI: Nhắc ghi chép chi tiêu'
    assert sent['MessageAttributes'] == {'userId': {'DataType': 'String', 'StringValue': SUB}}


def test_gsi_pagination_and_stale_projection(reminder, monkeypatch):
    db, _ = reminder
    _profile(dailyReminderEnabled=True)
    _profile(OTHER, dailyReminderEnabled=True)
    # Mô phỏng hồ sơ đã tắt nhưng vẫn còn trong kết quả GSI.
    disabled = '00000000-0000-0000-0000-000000000000'
    db_helper.put(db_helper.new_item(disabled, 'PROFILE', dailyReminderEnabled=False,
                                    GSI2PK='REMINDER', GSI2SK=f'USER#{disabled}'))
    real_query = db.query
    pages = []

    def query(**kwargs):
        if kwargs.get('IndexName') == 'GSI2':
            pages.append(kwargs.get('ExclusiveStartKey'))
            return real_query(**kwargs, Limit=1)
        return real_query(**kwargs)

    monkeypatch.setattr(db, 'query', query)
    assert _run() == 2
    assert len(pages) >= 3 and pages[0] is None and all(pages[1:])
    assert not _messages(disabled)


def test_disable_between_profile_read_and_commit_blocks_delivery(reminder, monkeypatch):
    _profile(dailyReminderEnabled=True)

    def disable(sub, day):
        _profile(sub, dailyReminderEnabled=False)
        return False

    monkeypatch.setattr(daily_reminder, '_has_transaction', disable)
    assert _run() == 0
    assert db_helper.get(SUB, MARKER) is None
    assert not _messages()


def test_sns_failure_keeps_in_app_notification_and_cannot_resend(reminder, caplog):
    _, sns = reminder
    _profile(dailyReminderEnabled=True, notifyEmail=True)
    sns.publish.side_effect = RuntimeError(f'sensitive {SUB}')
    assert _run() == 1
    assert _run() == 0
    assert len(_messages()) == 1
    sns.publish.assert_called_once()
    assert 'daily_reminder_email' in caplog.text and SUB not in caplog.text


def test_late_retry_from_previous_day_does_not_send_for_today(reminder):
    _profile(dailyReminderEnabled=True)
    stale = {'scheduledTime': '2026-11-30T14:00:00Z'}
    assert daily_reminder.lambda_handler(stale, None)['reminded'] == 0
    assert not _messages()
    assert _run() == 1
