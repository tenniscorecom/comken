"""Table.lookup() のテスト。"""

import pytest

from comken.core.table import Table
from comken.exceptions import TableColumnNotFoundError, TableDuplicateKeyError


def _master(rows: list[tuple[object, object]]) -> Table:
    return Table(["会社", "日数"], [{"会社": key, "日数": value} for key, value in rows])


def test_key_is_normalized_and_value_is_kept() -> None:
    lookup = _master([(1001, 15), (" Ａ社 ", 7)]).lookup("会社", "日数")

    assert lookup == {"1001": 15, "A社": 7}


def test_blank_keys_are_skipped() -> None:
    lookup = _master([("", 1), (None, 2), ("B社", 3)]).lookup("会社", "日数")

    assert lookup == {"B社": 3}


def test_duplicate_key_stops() -> None:
    with pytest.raises(TableDuplicateKeyError):
        _master([("1001", 15), (1001, 20)]).lookup("会社", "日数")


def test_missing_column() -> None:
    with pytest.raises(TableColumnNotFoundError):
        _master([("A社", 1)]).lookup("会社", "期間")
