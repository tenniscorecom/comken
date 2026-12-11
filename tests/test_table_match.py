"""Table.match / Table.map_column / zero_pad のテスト。"""

import pytest

from comken.core.table import Table
from comken.core.text import zero_pad
from comken.exceptions.tables import (
    InvalidTableInputError,
    TableColumnNotFoundError,
    TableDuplicateKeyError,
    TableError,
)


def _sales() -> Table:
    return Table(
        ["顧客ID", "金額"],
        [
            {"顧客ID": "1001", "金額": 100},
            {"顧客ID": "1002", "金額": 200},
            {"顧客ID": "1001", "金額": 300},
            {"顧客ID": "9999", "金額": 400},
            {"顧客ID": "", "金額": 500},
        ],
    )


def _customers() -> Table:
    return Table(
        ["ID", "氏名"],
        [
            {"ID": 1001.0, "氏名": "山田"},
            {"ID": 1002, "氏名": "鈴木"},
            {"ID": 1003, "氏名": "佐藤"},
        ],
    )


class TestMatch:
    def test_splits_rows_into_matched_and_unmatched(self) -> None:
        result = _sales().match(_customers(), key="顧客ID", other_key="ID")

        assert result.matched.columns == ["顧客ID", "金額", "氏名"]
        assert result.matched == [
            {"顧客ID": "1001", "金額": 100, "氏名": "山田"},
            {"顧客ID": "1002", "金額": 200, "氏名": "鈴木"},
            {"顧客ID": "1001", "金額": 300, "氏名": "山田"},
        ]
        assert result.only_self == [
            {"顧客ID": "9999", "金額": 400},
            {"顧客ID": "", "金額": 500},
        ]
        assert result.only_other == [{"ID": 1003, "氏名": "佐藤"}]

    def test_other_key_defaults_to_key(self) -> None:
        left = Table(["ID", "A"], [{"ID": "1", "A": "a"}])
        right = Table(["ID", "B"], [{"ID": "1", "B": "b"}])

        result = left.match(right, key="ID")

        assert result.matched == [{"ID": "1", "A": "a", "B": "b"}]

    def test_compound_key(self) -> None:
        left = Table(["支店", "ID"], [{"支店": "東", "ID": "1"}, {"支店": "西", "ID": "1"}])
        right = Table(["店", "番号", "名"], [{"店": "西", "番号": "1", "名": "x"}])

        result = left.match(right, key=["支店", "ID"], other_key=["店", "番号"])

        assert result.matched == [{"支店": "西", "ID": "1", "名": "x"}]
        assert result.only_self == [{"支店": "東", "ID": "1"}]

    def test_leading_zero_keys_do_not_match_without_zero_pad(self) -> None:
        left = Table(["ID"], [{"ID": "0001"}])
        right = Table(["ID"], [{"ID": 1}])

        assert len(left.match(right, key="ID").matched) == 0
        padded = right.map_column("ID", lambda value: zero_pad(value, 4))
        assert len(left.match(padded, key="ID").matched) == 1

    def test_duplicate_key_in_other_raises(self) -> None:
        right = Table(["ID", "氏名"], [{"ID": "1", "氏名": "a"}, {"ID": "1", "氏名": "b"}])

        with pytest.raises(TableDuplicateKeyError):
            Table(["ID"], [{"ID": "1"}]).match(right, key="ID")

    def test_same_column_name_outside_key_raises(self) -> None:
        left = Table(["ID", "氏名"], [{"ID": "1", "氏名": "a"}])
        right = Table(["ID", "氏名"], [{"ID": "1", "氏名": "b"}])

        with pytest.raises(TableError, match="氏名"):
            left.match(right, key="ID")

    def test_key_count_mismatch_raises(self) -> None:
        with pytest.raises(TableError, match="キー列の数"):
            _sales().match(_customers(), key="顧客ID", other_key=["ID", "氏名"])

    def test_missing_key_column_raises(self) -> None:
        with pytest.raises(TableColumnNotFoundError):
            _sales().match(_customers(), key="顧客ID")

    def test_other_must_be_table(self) -> None:
        with pytest.raises(InvalidTableInputError):
            _sales().match([{"ID": "1"}], key="顧客ID")  # type: ignore[arg-type]

    def test_results_do_not_share_rows_with_inputs(self) -> None:
        sales = _sales()
        result = sales.match(_customers(), key="顧客ID", other_key="ID")

        result.matched.replace([])
        result.only_self.append({"顧客ID": "x", "金額": 0})

        assert len(sales) == 5


class TestMapColumn:
    def test_applies_function_to_every_value(self) -> None:
        table = Table(["ID", "金額"], [{"ID": "a", "金額": 1}, {"ID": "b", "金額": 2}])

        result = table.map_column("金額", lambda value: value * 2)

        assert result == [{"ID": "a", "金額": 2}, {"ID": "b", "金額": 4}]
        assert table.column("金額") == [1, 2]

    def test_none_from_function_becomes_empty(self) -> None:
        table = Table(["A"], [{"A": "x"}])

        assert table.map_column("A", lambda value: None).column("A") == [""]

    def test_drops_types_only_for_mapped_column(self) -> None:
        table = Table(["A", "B"], [{"A": "1", "B": "2"}], types={"A": int, "B": int})

        result = table.map_column("A", str)

        assert result.types == {"B": int}

    def test_function_error_shows_row_and_value(self) -> None:
        table = Table(["金額"], [{"金額": 1}, {"金額": "abc"}])

        with pytest.raises(TableError, match=r"2件目.*abc"):
            table.map_column("金額", lambda value: value + 1)

    def test_missing_column_raises(self) -> None:
        with pytest.raises(TableColumnNotFoundError):
            Table(["A"], [{"A": 1}]).map_column("B", str)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1001.0, "0000001001"),
        (1001, "0000001001"),
        (" 1001 ", "0000001001"),
        ("", ""),
        (None, ""),
        ("   ", ""),
        ("12345678901", "12345678901"),
    ],
)
def test_zero_pad(value: object, expected: str) -> None:
    assert zero_pad(value, 10) == expected
