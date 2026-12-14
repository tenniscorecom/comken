"""Table のエラー文言が、何が悪くて何をすればよいかを言うことのテスト。"""

import pytest

from comken.core.table import Table
from comken.exceptions import TableError
from comken.exceptions.tables import TableColumnNotFoundError


def test_missing_column_lists_existing_columns() -> None:
    table = Table(["顧客番号", "氏名"], [{"顧客番号": 1, "氏名": "山田"}])

    with pytest.raises(TableColumnNotFoundError) as caught:
        table.sort_by("顧客番号 ")

    message = str(caught.value)
    assert "今ある列: ['顧客番号', '氏名']" in message
    assert "対処:" in message


def test_concat_names_columns_on_each_side() -> None:
    tokyo = Table(["担当", "金額"], [{"担当": "山田", "金額": 1}])
    osaka = Table(["担当者", "金額"], [{"担当者": "佐藤", "金額": 2}])

    with pytest.raises(TableError) as caught:
        tokyo.concat(osaka)

    message = str(caught.value)
    assert "こちらにだけある列: ['担当']" in message
    assert "つなぐ表にだけある列: ['担当者']" in message


def test_conversion_error_does_not_show_value() -> None:
    """値は顧客情報のことがあるので出さず、型名だけ言う。"""
    with pytest.raises(TableError) as caught:
        Table(["金額"], [{"金額": "山田様分"}], types={"金額": int})

    message = str(caught.value)
    assert "山田様分" not in message
    assert "列「金額」の値（str）を型変換できません" in message


def test_conversion_error_on_blank_tells_how_to_allow_blank() -> None:
    with pytest.raises(TableError) as caught:
        Table(["金額"], [{"金額": ""}], types={"金額": int})

    message = str(caught.value)
    assert "列「金額」の空欄" in message
    assert "lambda v:" in message
