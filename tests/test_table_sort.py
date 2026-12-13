"""Table.sort_by() のテスト。"""

import datetime

import pytest

from comken.core.table import Table
from comken.exceptions import TableColumnNotFoundError, TableError


def _sales() -> Table:
    return Table(
        ["担当", "支店", "金額"],
        [
            {"担当": "A", "支店": "名古屋", "金額": 300},
            {"担当": "B", "支店": "岐阜", "金額": ""},
            {"担当": "C", "支店": "名古屋", "金額": 100},
            {"担当": "D", "支店": "岐阜", "金額": 300},
        ],
    )


def test_sorts_ascending_and_puts_blank_last() -> None:
    """Excel から読んだ整数の列に空欄があっても止まらず、空欄は最後に来る。"""
    assert _sales().sort_by("金額").column("担当") == ["C", "A", "D", "B"]


def test_desc_keeps_blank_last_and_ties_in_original_order() -> None:
    """大きい順でも空欄は最後。同じ値（A と D の 300）は元の順のまま。"""
    assert _sales().sort_by("金額", desc=True).column("担当") == ["A", "D", "C", "B"]


def test_left_column_has_priority() -> None:
    """支店で並べ、同じ支店の中は金額で並べる（金額だけで並べた順とは違う結果になる）。"""
    table = Table(
        ["支店", "金額"],
        [
            {"支店": "名古屋", "金額": 300},
            {"支店": "岐阜", "金額": 50},
            {"支店": "名古屋", "金額": 100},
            {"支店": "岐阜", "金額": ""},
        ],
    )
    result = table.sort_by("支店", "金額")
    assert [(row["支店"], row["金額"]) for row in result] == [
        ("名古屋", 100),
        ("名古屋", 300),
        ("岐阜", 50),
        ("岐阜", ""),
    ]


def test_none_from_converter_is_treated_as_blank() -> None:
    """``types=`` の変換関数が空欄で ``None`` を返しても、空として最後に置く。"""
    table = Table(
        ["ID", "日付"],
        [{"ID": 1, "日付": ""}, {"ID": 2, "日付": "2026-11-02"}, {"ID": 3, "日付": "2026-11-01"}],
        types={"日付": lambda value: datetime.date.fromisoformat(value) if value else None},
    )
    assert table.sort_by("日付").column("ID") == [3, 2, 1]


def test_does_not_change_original_and_keeps_types() -> None:
    converter = int
    table = Table(["金額"], [{"金額": "2"}, {"金額": "1"}], types={"金額": converter})
    result = table.sort_by("金額")
    assert table.column("金額") == [2, 1]
    assert result.column("金額") == [1, 2]
    assert result.types == {"金額": converter}


def test_mixed_types_raise_table_error_without_values() -> None:
    """文字列と数値が混ざっていたら、型の名前と対処を出して止める（値は出さない）。"""
    table = Table(
        ["顧客", "金額"],
        [{"顧客": "山田", "金額": "秘密の100"}, {"顧客": "佐藤", "金額": 5}],
    )
    with pytest.raises(TableError) as exc_info:
        table.sort_by("金額")
    message = str(exc_info.value)
    assert "金額" in message
    assert "int, str" in message
    assert "map_column" in message
    assert "秘密の100" not in message


def test_missing_column_raises() -> None:
    with pytest.raises(TableColumnNotFoundError):
        _sales().sort_by("無い列")


def test_no_column_raises() -> None:
    with pytest.raises(TableError, match="列名が渡されていません"):
        _sales().sort_by()
