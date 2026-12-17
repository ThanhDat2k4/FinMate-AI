from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from common import db_helper
from handlers import summary_export
from test_finmate import OTHER, SUB, TABLE, event, payload
from test_v5_pytest import BILL, _expense, _freeze_db_time, storage


DEFAULTS = dict.fromkeys(('food', 'groceries', 'transport', 'entertainment', 'study', 'other'), 0)


@pytest.fixture(autouse=True)
def trends_clock(monkeypatch):
    now = datetime(2026, 11, 25, 12, tzinfo=ZoneInfo('Asia/Ho_Chi_Minh'))
    monkeypatch.setattr(summary_export, 'clock', lambda: now)


def _trends(status=200, sub=SUB, **params):
    request = event('GET', '/trends/weekly', sub=sub, queryStringParameters=params)
    return payload(summary_export.lambda_handler(request, None), status)


def _put(day, amount, category='food', sub=SUB, prefix='EXPENSE', suffix='item'):
    db_helper.put(db_helper.new_item(sub, f'{prefix}#{day}#{suffix}', spentDate=day,
                                      amount=Decimal(amount), categoryId=category))


def test_b1_three_weeks_zero_defaults_custom_and_owner(storage, monkeypatch):
    db, _ = storage
    real_query = db.query
    calls = []

    def query(**kwargs):
        calls.append(kwargs)
        return real_query(**kwargs)

    monkeypatch.setattr(db, 'query', query)
    _put('2026-11-02', 12000)
    _put('2026-11-03', 3000, 'custom-coffee')
    _put('2026-11-22', 9000, 'transport')
    _put('2026-11-22', 100, sub=OTHER)
    _put('2026-11-13', 7000, prefix='INCOME')
    _put('2026-11-01', 100)

    result = _trends(weeks='3', endDate='2026-11-22')
    assert (result['timezone'], result['weekStartDay'], result['averagePerWeek']) == ('Asia/Ho_Chi_Minh', 'MONDAY', 8000)
    weeks = result['weeks']
    assert [row['weekStart'] for row in weeks] == ['2026-11-02', '2026-11-09', '2026-11-16']
    assert [row['totalSpent'] for row in weeks] == [15000, 0, 9000]
    assert [row['byCategory'] for row in weeks] == [
        {**DEFAULTS, 'food': 12000, 'custom-coffee': 3000}, DEFAULTS, {**DEFAULTS, 'transport': 9000},
    ]
    assert not any(row['isPartial'] for row in weeks)
    assert len(calls) == 1


def test_b2_sunday_2330_and_monday_0000_vietnam(storage, monkeypatch):
    body = {key: value for key, value in BILL.items() if key != 'spentDate'}
    _freeze_db_time(monkeypatch, datetime(2026, 11, 22, 16, 30, tzinfo=UTC))
    sunday = _expense(body)
    _freeze_db_time(monkeypatch, datetime(2026, 11, 22, 17, tzinfo=UTC))
    monday = _expense({**body, 'amount': 8000})

    assert (sunday['spentDate'], monday['spentDate']) == ('2026-11-22', '2026-11-23')
    weeks = _trends(weeks='2')['weeks']
    assert [(row['weekStart'], row['weekEnd'], row['totalSpent']) for row in weeks] == [
        ('2026-11-16', '2026-11-22', 12000), ('2026-11-23', '2026-11-29', 8000),
    ]


def test_b3_partial_week_excluded_from_average_and_future_expenses(storage):
    _put('2026-11-22', 12001)
    _put('2026-11-25', 80000)
    _put('2026-11-27', 90000)
    result = _trends(weeks='3')
    assert [(row['totalSpent'], row['isPartial']) for row in result['weeks']] == [
        (0, False), (12001, False), (80000, True),
    ]
    assert result['averagePerWeek'] == 6001
    assert _trends(weeks='1')['averagePerWeek'] == 0
    assert len(_trends()['weeks']) == 8
    assert len(_trends(weeks='12')['weeks']) == 12


@pytest.mark.parametrize('invalid', ['13', '0', '-1', '1.5', 'abc', ''])
def test_b4_invalid_weeks(storage, invalid):
    assert _trends(400, weeks=invalid)['error']['code'] == 'VALIDATION_ERROR'


@pytest.mark.parametrize('end', ['2026-11-26', '2026-11-99', '0001-01-01'])
def test_invalid_end_date(storage, end):
    assert _trends(400, endDate=end)['error']['code'] == 'VALIDATION_ERROR'


@pytest.mark.parametrize(('count', 'status'), [(2000, 200), (2001, 400)])
def test_query_item_cap_across_dynamodb_pages(storage, monkeypatch, count, status):
    db, _ = storage
    day = '2026-11-18'
    for start in range(0, count, 25):
        requests = []
        for index in range(start, min(start + 25, count)):
            item = db_helper.new_item(SUB, f'EXPENSE#{day}#{index:06}', spentDate=day,
                                      categoryId='food', amount=Decimal(1))
            requests.append({'PutRequest': {'Item': db_helper.pack(item)}})
        db.batch_write_item(RequestItems={TABLE: requests})

    real_query = db.query
    calls = []

    def split_pages(**kwargs):
        calls.append(kwargs)
        return real_query(**{**kwargs, 'Limit': min(kwargs['Limit'], 1000)})

    monkeypatch.setattr(db, 'query', split_pages)
    result = _trends(status, weeks='1', endDate='2026-11-22')
    assert len(calls) >= 2
    assert 'ExclusiveStartKey' not in calls[0]
    assert all('ExclusiveStartKey' in call for call in calls[1:])
    assert all(call['KeyConditionExpression'] == calls[0]['KeyConditionExpression']
               and call['ExpressionAttributeValues'] == calls[0]['ExpressionAttributeValues'] for call in calls)
    if status == 400:
        assert result['error'] == {'code': 'VALIDATION_ERROR', 'message': 'Khoảng thời gian quá lớn, hãy giảm số tuần'}
    else:
        assert result['weeks'][0]['totalSpent'] == 2000
