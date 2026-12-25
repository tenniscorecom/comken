"""Table と pandas の DataFrame の行き来。"""

import subprocess
import sys
from datetime import date

import pandas as pd
import pytest

from comken.core.table import Table
from comken.exceptions import TableError


def test_round_trip_keeps_values() -> None:
    """先頭の 0・日付・空欄が、行って戻っても変わらない。"""
    table = Table(
        ["番号", "数", "日"],
        [
            {"番号": "0123", "数": 1, "日": date(2026, 12, 25)},
            {"番号": "", "数": "", "日": ""},
        ],
    )

    assert Table.from_dataframe(table.to_dataframe()) == table


def test_empty_table_keeps_columns() -> None:
    df = Table(["番号", "数"], []).to_dataframe()

    assert list(df.columns) == ["番号", "数"]
    assert Table.from_dataframe(df).columns == ["番号", "数"]


def test_blank_after_merge_becomes_empty_string() -> None:
    """結合で相手が無かった行の NaN・NaT は、Table の空（""）になる。"""
    left = pd.DataFrame({"番号": ["01", "02"]})
    right = pd.DataFrame(
        {"番号": ["01"], "名前": ["青木"], "額": [5], "期限": [pd.Timestamp("2026-12-01")]}
    )

    table = Table.from_dataframe(left.merge(right, how="left", on="番号"))

    assert table[0]["期限"] == pd.Timestamp("2026-12-01")
    assert table[1] == {"番号": "02", "名前": "", "額": "", "期限": ""}


def test_types_convert_float_back_to_int() -> None:
    df = pd.DataFrame({"額": [5, None]})

    table = Table.from_dataframe(df, types={"額": lambda value: int(value) if value != "" else ""})

    assert [repr(row["額"]) for row in table] == ["5", "''"]


def test_named_index_stops() -> None:
    """集計のキーは index に入る。黙って捨てると、どの支店の値か分からなくなる。"""
    df = pd.DataFrame({"支店": ["東", "東", "西"], "額": [1, 2, 3]})

    with pytest.raises(TableError, match="reset_index"):
        Table.from_dataframe(df.groupby("支店").sum())

    summary = Table.from_dataframe(df.groupby("支店").sum().reset_index())
    assert summary.lookup("支店", "額") == {"東": 3, "西": 3}


def test_filtered_dataframe_is_accepted() -> None:
    """行を絞ると行番号が飛ぶだけなので、止めない。"""
    df = pd.DataFrame({"額": [1, 2, 3]})

    assert Table.from_dataframe(df[df["額"] > 1]).column("額") == [2, 3]


def test_duplicate_columns_stop() -> None:
    with pytest.raises(TableError, match="重複"):
        Table.from_dataframe(pd.DataFrame([[1, 2]], columns=["額", "額"]))


def test_comken_does_not_import_pandas() -> None:
    """pandas の無い PC でも Table が使えるよう、変換するときまで読み込まない。"""
    code = "import sys, comken.core.table; sys.exit('pandas' in sys.modules)"

    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
