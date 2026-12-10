"""テーブル名だけで読み書きする read_table / replace_table / append_table のテスト。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest
from openpyxl import Workbook
from openpyxl.worksheet.table import Table as OpenPyXLTable

from comken.exceptions import ExcelError, TableError
from comken.toolbox.excel import Excel


def _records(frame: pd.DataFrame) -> list[dict]:
    return frame.to_dict("records")


def _make_book(path: Path) -> None:
    """2 枚のシートに 1 つずつテーブルがあるブックを作る。"""
    workbook = Workbook()
    first = workbook.active
    assert first is not None
    first.title = "Sheet1"
    first.append(["タイトル行（表の外）"])
    first.append(["ID", "名前"])
    first.append([1001, "山田"])
    first.add_table(OpenPyXLTable(displayName="クエリ1", ref="A2:B3"))
    second = workbook.create_sheet("PY_顧客")
    second.append(["ID", "担当"])
    second.append([1001, "佐藤"])
    second.add_table(OpenPyXLTable(displayName="PY_T_顧客", ref="A1:B2"))
    workbook.save(path)


class TestOpenpyxl:
    def test_reads_table_on_any_sheet_by_name_only(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path, read_only=True) as excel:
            assert _records(excel.read_table("クエリ1")) == [{"ID": 1001, "名前": "山田"}]
            assert _records(excel.read_table("PY_T_顧客")) == [{"ID": 1001, "担当": "佐藤"}]

    def test_same_result_as_sheet_table_read(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path, read_only=True, dtype={"ID": str}) as excel:
            by_name = excel.read_table("クエリ1")
            pd.testing.assert_frame_equal(by_name, excel.sheet("Sheet1").table("クエリ1").read())
        assert by_name["ID"].tolist() == ["1001"]

    def test_dtype_str_keeps_integer_ids_when_column_has_blank(self, tmp_path) -> None:
        """空のセルがある整数の列も、``dtype=str`` なら ``"1001"``（``"1001.0"`` にしない）。"""
        path = tmp_path / "blank.xlsx"
        with Excel(path) as excel:
            excel.write(
                "PY_顧客",
                "PY_T_顧客",
                pd.DataFrame(
                    {"ID": [1001, None, 1003], "件数": [1, None, 3], "名前": ["a", "b", "c"]}
                ),
            )

        with Excel(path, read_only=True, dtype={"ID": str}) as excel:
            frame = excel.read_table("PY_T_顧客")

        assert frame["ID"].tolist()[0] == "1001"
        assert frame["ID"].tolist()[2] == "1003"
        assert frame["ID"].isna().tolist() == [False, True, False]
        # 型を指定していない列は、これまでどおり pandas が推測する
        assert frame["件数"].dtype == "float64"

    def test_missing_table_lists_existing_names(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path, read_only=True) as excel, pytest.raises(ExcelError) as caught:
            excel.read_table("顧客")

        message = str(caught.value)
        assert "テーブルが見つかりません: 顧客" in message
        assert "クエリ1" in message
        assert "PY_T_顧客" in message


class TestWriteByName:
    def test_replace_table_finds_sheet_by_table_name(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel:
            excel.replace_table("PY_T_顧客", pd.DataFrame({"ID": [2001], "担当": ["高橋"]}))
        with Excel(path, read_only=True) as excel:
            assert _records(excel.read_table("PY_T_顧客")) == [{"ID": 2001, "担当": "高橋"}]

    def test_append_table_adds_rows(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel:
            excel.append_table("PY_T_顧客", pd.DataFrame({"ID": [1002], "担当": ["高橋"]}))
        with Excel(path, read_only=True) as excel:
            assert excel.read_table("PY_T_顧客")["担当"].tolist() == ["佐藤", "高橋"]

    @pytest.mark.parametrize("method", ["replace_table", "append_table"])
    def test_table_without_prefix_is_not_written(self, tmp_path, method: str) -> None:
        """ODBC・人が作った表（接頭辞なし）へは、名前で指定しても書き込まない。"""
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel, pytest.raises(ExcelError, match="PY_"):
            getattr(excel, method)("クエリ1", pd.DataFrame({"ID": [1], "名前": ["x"]}))

    def test_missing_table_lists_existing_names(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel, pytest.raises(ExcelError, match="クエリ1"):
            excel.replace_table("PY_T_無い", pd.DataFrame(columns=["ID"]))


# ---- COM（Excel 実機を使わず、ListObject を偽物で差し込む） ----

win32com = pytest.importorskip("win32com")

from comken.toolbox.windows.excel_com import (  # noqa: E402
    ExcelCOMHandler,
    to_plain_value,
)


def _fake_list_object(name: str, values: tuple[tuple[object, ...], ...]) -> MagicMock:
    list_object = MagicMock()
    list_object.Name = name
    list_object.Range.Value = values
    return list_object


def _com_handler_with_tables(*list_objects: MagicMock) -> ExcelCOMHandler:
    """``_wb.Worksheets[*].ListObjects`` だけを持つ ``ExcelCOMHandler`` を作る。"""
    worksheet = MagicMock()
    worksheet.ListObjects = list(list_objects)
    handler = ExcelCOMHandler.__new__(ExcelCOMHandler)
    handler._wb = MagicMock()
    handler._wb.Worksheets = [worksheet]
    return handler


def _com_excel(tmp_path, handler: ExcelCOMHandler, *, dtype=None) -> Excel:
    path = tmp_path / "book.xlsx"
    path.write_bytes(b"")
    excel = Excel(path, engine="com", local_copy=False, dtype=dtype)
    excel._com_handler = handler
    excel._is_open = True
    excel._is_closed = False
    return excel


class TestCom:
    def test_reads_like_openpyxl(self, tmp_path) -> None:
        """COM の 1001.0 は openpyxl と同じ 1001 になり、空の行は除かれる。"""
        handler = _com_handler_with_tables(
            _fake_list_object(
                "顧客",
                (("ID", "名前", "金額"), (1001.0, "山田", 1.5), (None, None, None)),
            )
        )

        result = _com_excel(tmp_path, handler).read_table("顧客")

        assert _records(result) == [{"ID": 1001, "名前": "山田", "金額": 1.5}]
        assert result["ID"].dtype == "int64"

    def test_dtype_is_applied(self, tmp_path) -> None:
        handler = _com_handler_with_tables(_fake_list_object("顧客", (("ID",), (1001.0,))))

        result = _com_excel(tmp_path, handler, dtype={"ID": str}).read_table("顧客")

        assert result["ID"].tolist() == ["1001"]

    def test_missing_table_lists_existing_names(self, tmp_path) -> None:
        handler = _com_handler_with_tables(_fake_list_object("クエリ1", (("ID",),)))

        with pytest.raises(ExcelError, match=r"顧客.*クエリ1"):
            _com_excel(tmp_path, handler).read_table("顧客")

    def test_duplicate_header_raises(self, tmp_path) -> None:
        handler = _com_handler_with_tables(_fake_list_object("顧客", (("ID", "ID"), (1.0, 2.0))))

        with pytest.raises(ExcelError, match="同じ見出し"):
            _com_excel(tmp_path, handler).read_table("顧客")

    @pytest.mark.parametrize("method", ["replace_table", "append_table"])
    def test_write_is_refused(self, tmp_path, method: str) -> None:
        handler = _com_handler_with_tables(_fake_list_object("PY_T_顧客", (("ID",),)))

        with pytest.raises(TableError, match="openpyxl"):
            getattr(_com_excel(tmp_path, handler), method)("PY_T_顧客", pd.DataFrame({"ID": [1]}))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1001.0, 1001),
        (1.5, 1.5),
        ("1001.0", "1001.0"),
        (None, None),
        (datetime(2026, 12, 9, 10, 30, tzinfo=UTC), datetime(2026, 12, 9, 10, 30)),  # noqa: DTZ001
    ],
)
def test_to_plain_value(value: object, expected: object) -> None:
    result = to_plain_value(value)

    assert result == expected
    assert type(result) is type(expected)
