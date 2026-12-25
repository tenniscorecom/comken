"""Table の rename・drop_duplicates・複数の concat。"""

import pytest

from comken.core.table import Table
from comken.exceptions import TableError


def test_rename_keeps_order_other_columns_and_types() -> None:
    table = Table(["番号", "金額"], [{"番号": "1", "金額": "20"}], types={"金額": int})

    renamed = table.rename({"金額": "売上"})
    renamed.append({"番号": "2", "売上": "30"})

    assert renamed.columns == ["番号", "売上"]
    assert renamed.column("売上") == [20, 30]


def test_rename_can_swap_two_columns() -> None:
    table = Table(["旧", "新"], [{"旧": 1, "新": 2}])

    assert table.rename({"旧": "新", "新": "旧"}).to_rows() == [{"新": 1, "旧": 2}]


@pytest.mark.parametrize("names", [{"無い列": "x"}, {"a": "b"}])
def test_rename_stops_on_unknown_or_colliding_name(names) -> None:
    with pytest.raises(TableError):
        Table(["a", "b"], []).rename(names)


def test_drop_duplicates_keeps_first_row_with_normalized_keys() -> None:
    rows = [("1001", "甲"), (1001, "乙"), ("1002 ", "丙"), ("1002", "丁")]
    table = Table(["ID", "名"], [{"ID": key, "名": name} for key, name in rows])

    assert table.drop_duplicates("ID").column("名") == ["甲", "丙"]


def test_drop_duplicates_with_two_keys_and_blank_keys() -> None:
    rows = [("東", "a"), ("東", "b"), ("東", "a"), ("", ""), ("", "")]
    table = Table(["支店", "商品"], [{"支店": x, "商品": y} for x, y in rows])

    # 両方が空の行は、同じものか分からないので残す
    assert len(table.drop_duplicates("支店", "商品")) == 4


@pytest.mark.parametrize("keys", [(), ("無い列",)])
def test_drop_duplicates_stops_without_valid_key(keys) -> None:
    with pytest.raises(TableError):
        Table(["a"], []).drop_duplicates(*keys)


def test_concat_many_tables_in_order_without_changing_originals() -> None:
    tables = [Table(["a", "b"], [{"a": number, "b": 0}]) for number in range(3)]

    result = tables[0].concat(*tables[1:])
    result.append({"a": 9, "b": 9})

    assert result.column("a") == [0, 1, 2, 9]
    assert [len(table) for table in tables] == [1, 1, 1]


def test_concat_checks_columns_of_every_table() -> None:
    table = Table(["a"], [])

    with pytest.raises(TableError):
        table.concat(table, Table(["b"], []))


def test_add_column_from_function_and_list_keeps_types_and_original() -> None:
    table = Table(["金額"], [{"金額": "10"}, {"金額": "20"}], types={"金額": int})

    result = table.add_column("倍", lambda row: row["金額"] * 2).add_column("Id", ["a", None])
    result.append({"金額": "30", "倍": 60, "Id": "c"})

    assert result.columns == ["金額", "倍", "Id"]
    assert result.column("倍") == [20, 40, 60]
    assert result.column("Id") == ["a", "", "c"]
    assert result.column("金額") == [10, 20, 30]
    assert table.columns == ["金額"]


def test_add_column_function_cannot_change_existing_values() -> None:
    table = Table(["a"], [{"a": 1}])

    result = table.add_column("b", lambda row: row.pop("a"))

    assert result.to_rows() == [{"a": 1, "b": 1}]
    assert table.column("a") == [1]


@pytest.mark.parametrize(
    ("column", "values", "message"),
    [
        ("a", [1, 2], "もうあります"),
        ("b", [1], "行の数"),
        ("b", lambda row: 1 / row["a"], "2件目"),
    ],
)
def test_add_column_stops_on_bad_input(column, values, message) -> None:
    with pytest.raises(TableError, match=message):
        Table(["a"], [{"a": 1}, {"a": 0}]).add_column(column, values)
