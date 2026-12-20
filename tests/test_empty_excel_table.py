"""ExcelTable.read() の空テーブル検出と例外メッセージを確認する。"""

from unittest.mock import patch

import pytest

from comken.core.table import Table
from comken.exceptions import (
    ExcelError,
    TableError,
)
from comken.toolbox.excel import Excel


def test_read_raises_when_range_read_returns_no_rows(tmp_path) -> None:
    """COM 等でテーブル範囲の読み取りが 0 行のときに例外を投げる。"""
    path = tmp_path / "no_data.xlsx"
    with Excel(path) as excel:
        table = excel.create_sheet("PY_Users").create_table(
            "PY_T_Users", Table(["id"], [{"id": 1}])
        )
        # 数式を入れて COM 経路を強制する
        table._worksheet["B2"] = "=A2*2"

    with Excel(path) as excel:
        table = excel.sheet("PY_Users").table()
        # COM 読み込みを空結果にして rows が空になるシナリオを作る
        with (
            patch.object(excel, "_read_range_with_com", return_value=[]),
            pytest.raises(ExcelError) as exc_info,
        ):
            table.read(force_com=True)

        # シート名ではなくテーブル名を出す（1 シートに表が複数あると、シート名では区別できない）
        assert "「PY_T_Users」" in str(exc_info.value)
        assert "テーブル範囲を読み取れませんでした" in str(exc_info.value)


def test_read_uses_header_error_when_header_row_is_empty(tmp_path) -> None:
    """読み取り結果にヘッダ行があれば、空見出しとして検証する。"""
    path = tmp_path / "no_header.xlsx"
    with Excel(path) as excel:
        table = excel.create_sheet("PY_Users").create_table(
            "PY_T_Users", Table(["id"], [{"id": 1}])
        )

        with (
            patch.object(excel, "_read_range_with_com", return_value=[(None,)]),
            pytest.raises(ExcelError) as exc_info,
        ):
            table.read(force_com=True)

    assert "列番号: [1]" in str(exc_info.value)


def test_replace_on_empty_table_adds_first_data_row(tmp_path) -> None:
    """データ行が 0 個の既存テーブルへ ``replace()`` しても例外が出ず、ref が縮む。"""
    path = tmp_path / "empty.xlsx"
    with Excel(path) as excel:
        table = excel.create_sheet("PY_Users").create_table("PY_T_Users", Table(["id", "name"], []))
        assert table.count() == 0
        # 既存テストでカバー済みの「後から 0 行で置換」とは別に、最初に 0 行の
        # テーブルへ ``replace()`` する場合の経路を検証する。 ``new_max_row`` が
        # ``min_row + max(len(rows), 1)`` で 1 行分に丸められる分岐を通る。
        table.replace(Table(["id", "name"], [{"id": 1, "name": "A"}]))
        assert table.read() == [{"id": 1, "name": "A"}]
        # ref は A1:B2（ヘッダ + 1 行）に収まる。assert 経路を通っていないことを
        # 副次的に確かめるため、openpyxl の ref 文字列で ref の形を見る
        excel_table = excel.sheet("PY_Users").table()._worksheet.tables["PY_T_Users"]
        assert excel_table.ref == "A1:B2"


def test_replace_with_empty_rows_raises_when_omitting_non_formula_column(
    tmp_path,
) -> None:
    """``replace()`` で 0 行にしたとき、非数式列を省くと ``ExcelError``。"""
    path = tmp_path / "shrink.xlsx"
    with Excel(path) as excel:
        table = excel.create_sheet("PY_Users").create_table(
            "PY_T_Users",
            Table(["id", "name"], [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]),
        )
        # 旧 ref は A1:B3。非数式列「name」を省いて 0 行で置換しようとすると
        # データ欠落を防ぐために例外になる。
        with pytest.raises(ExcelError) as exc_info:
            table.replace(Table(["id"], []))
        assert "name" in str(exc_info.value)
        # 既存データはそのまま残っている
        assert table._worksheet["A2"].value == 1
        assert table._worksheet["B2"].value == "A"
        assert table._worksheet["A3"].value == 2
        assert table._worksheet["B3"].value == "B"


def test_write_with_empty_table_clears_previous_rows(tmp_path) -> None:
    """前回 2 行あったテーブルを 0 行の表で書き直すと、前回の行が読めなくなる。

    Excel のテーブルは見出しの下に 1 行を残すので、その行の値も消さないと
    「前回の 1 行目」が残り、0 件の日にも前日の結果が読めてしまう。
    """
    path = tmp_path / "report.xlsx"
    columns = ["請求番号", "顧客ID"]
    rows = [{"請求番号": "INV1", "顧客ID": "1099"}, {"請求番号": "INV2", "顧客ID": "1099"}]
    with Excel(path) as excel:
        excel.write("PY_未登録", "PY_T_未登録", Table(columns, rows))
    with Excel(path) as excel:
        excel.write("PY_未登録", "PY_T_未登録", Table(columns, []))

    with Excel(path, read_only=True) as excel:
        assert len(excel.read_table("PY_T_未登録")) == 0
    with Excel(path) as excel:
        worksheet = excel.sheet("PY_未登録").table()._worksheet
        # 見出しは残り、残した 1 行は空、その下も空
        assert [worksheet["A1"].value, worksheet["B1"].value] == columns
        assert [worksheet["A2"].value, worksheet["B2"].value] == [None, None]
        assert [worksheet["A3"].value, worksheet["B3"].value] == [None, None]


def test_replace_with_empty_table_keeps_formula_in_remaining_row(tmp_path) -> None:
    """0 行で置き換えても、数式列の式は残した 1 行に残す（次に行が増えたときの元になる）。"""
    path = tmp_path / "formula.xlsx"
    with Excel(path) as excel:
        table = excel.create_sheet("PY_Users").create_table(
            "PY_T_Users", Table(["id", "金額"], [{"id": 1, "金額": 100}, {"id": 2, "金額": 200}])
        )
        worksheet = table._worksheet
        worksheet["C1"] = "税込"
        worksheet["C2"] = "=B2*1.1"
        worksheet["C3"] = "=B3*1.1"
        worksheet.tables["PY_T_Users"].ref = "A1:C3"

        table.replace(Table(["id", "金額"], []))

        assert [worksheet["A2"].value, worksheet["B2"].value] == [None, None]
        assert worksheet["C2"].value == "=B2*1.1"
        assert worksheet["C3"].value is None
        assert worksheet.tables["PY_T_Users"].ref == "A1:C2"


def test_replace_with_empty_list_raises(tmp_path) -> None:
    """``replace([])`` で空リストを渡したときは列無しの Table として例外。"""
    path = tmp_path / "keep_headers.xlsx"
    with Excel(path) as excel:
        table = excel.create_sheet("PY_Users").create_table(
            "PY_T_Users",
            Table(["id", "name"], [{"id": 1, "name": "A"}]),
        )
        with pytest.raises(TableError) as exc_info:
            table.replace([])
        assert "列のないTable" in str(exc_info.value)
        # 既存ヘッダとデータはそのまま残っている
        assert table._worksheet["A1"].value == "id"
        assert table._worksheet["B1"].value == "name"
        assert table._worksheet["A2"].value == 1
        assert table._worksheet["B2"].value == "A"
