"""テーブル名だけで読み書きする read_table / replace_table / append_table のテスト。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table as OpenPyXLTable

from comken.core.table import Table
from comken.exceptions import ExcelError, TableError
from comken.toolbox.excel import Excel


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
            assert excel.read_table("クエリ1") == [{"ID": 1001, "名前": "山田"}]
            assert excel.read_table("PY_T_顧客") == [{"ID": 1001, "担当": "佐藤"}]

    def test_same_result_as_sheet_table_read(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path, read_only=True, types={"ID": int}) as excel:
            assert excel.read_table("クエリ1") == excel.sheet("Sheet1").table("クエリ1").read()

    def test_missing_table_lists_existing_names(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path, read_only=True) as excel, pytest.raises(ExcelError) as caught:
            excel.read_table("顧客")

        message = str(caught.value)
        assert "テーブルが見つかりません: 顧客" in message
        assert "クエリ1" in message
        assert "PY_T_顧客" in message


# Excel のセルの日時はタイムゾーンを持たない
_BILLED_AT = datetime(2026, 12, 1)  # noqa: DTZ001


class TestCellTypes:
    """``types=`` に無い列も、セルの値の型のまま返す。"""

    def _make(self, path: Path) -> None:
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.title = "PY_請求"
        sheet.append(["請求番号", "請求額", "率", "請求日", "入金日", "顧客"])
        sheet.append([1001, 50000, 0.1, _BILLED_AT, None, "山田"])
        sheet.add_table(OpenPyXLTable(displayName="PY_T_請求", ref="A1:F2"))
        workbook.save(path)

    def test_numbers_and_dates_keep_their_type(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        self._make(path)

        with Excel(path, read_only=True) as excel:
            by_name = excel.read_table("PY_T_請求").to_rows()[0]
            by_sheet = excel.sheet("PY_請求").table().read().to_rows()[0]

        for row in (by_name, by_sheet):
            # 50000 == 50000.0 なので、値だけでなく型も確かめる
            assert [type(row[name]) for name in ("請求番号", "請求額", "率", "請求日")] == [
                int,
                int,
                float,
                datetime,
            ]
            assert row["請求日"] == _BILLED_AT
            assert row["入金日"] == ""
            assert row["顧客"] == "山田"

    def test_types_still_convert_listed_columns(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        self._make(path)

        with Excel(path, read_only=True, types={"請求番号": str}) as excel:
            row = excel.read_table("PY_T_請求").to_rows()[0]

        assert row["請求番号"] == "1001"
        assert type(row["請求額"]) is int

    def test_read_then_write_back_keeps_numbers_as_numbers(self, tmp_path) -> None:
        """読んで書き戻しても、数値のセルが「文字列として保存された数値」にならない。"""
        path = tmp_path / "book.xlsx"
        self._make(path)

        with Excel(path) as excel:
            table = excel.read_table("PY_T_請求")
            excel.replace_table("PY_T_請求", table)

        workbook = load_workbook(path)
        sheet = workbook["PY_請求"]
        assert [type(cell.value) for cell in sheet[2][:4]] == [int, int, float, datetime]
        workbook.close()


class TestWriteByName:
    def test_replace_table_finds_sheet_by_table_name(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel:
            excel.replace_table("PY_T_顧客", Table(["ID", "担当"], [{"ID": 2001, "担当": "高橋"}]))
        with Excel(path, read_only=True) as excel:
            assert excel.read_table("PY_T_顧客") == [{"ID": 2001, "担当": "高橋"}]

    def test_append_table_adds_rows(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel:
            excel.append_table("PY_T_顧客", {"ID": 1002, "担当": "高橋"})
        with Excel(path, read_only=True) as excel:
            assert excel.read_table("PY_T_顧客").column("担当") == ["佐藤", "高橋"]

    @pytest.mark.parametrize("method", ["replace_table", "append_table"])
    def test_table_without_prefix_is_not_written(self, tmp_path, method: str) -> None:
        """ODBC・人が作った表（接頭辞なし）へは、名前で指定しても書き込まない。"""
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel, pytest.raises(ExcelError, match="PY_"):
            getattr(excel, method)("クエリ1", [{"ID": 1, "名前": "x"}])

    def test_missing_table_lists_existing_names(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _make_book(path)

        with Excel(path) as excel, pytest.raises(ExcelError, match="クエリ1"):
            excel.replace_table("PY_T_無い", Table(["ID"], []))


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


def _com_excel(tmp_path, handler: ExcelCOMHandler, *, types=None) -> Excel:
    path = tmp_path / "book.xlsx"
    path.write_bytes(b"")
    excel = Excel(path, engine="com", local_copy=False, types=types)
    excel._com_handler = handler
    excel._is_open = True
    excel._is_closed = False
    return excel


class TestCom:
    def test_reads_like_openpyxl(self, tmp_path) -> None:
        """COM の 1001.0 は openpyxl と同じ int の 1001 になり、空の行は除かれる。"""
        handler = _com_handler_with_tables(
            _fake_list_object(
                "顧客",
                (("ID", "名前", "金額"), (1001.0, "山田", 1.5), (None, None, None)),
            )
        )

        result = _com_excel(tmp_path, handler).read_table("顧客")

        assert result == [{"ID": 1001, "名前": "山田", "金額": 1.5}]
        # 1001 == 1001.0 は True なので、int にそろったことは型で確かめる
        assert type(result.to_rows()[0]["ID"]) is int

    def test_typed_column_gets_int_not_float(self, tmp_path) -> None:
        handler = _com_handler_with_tables(_fake_list_object("顧客", (("ID",), (1001.0,))))

        result = _com_excel(tmp_path, handler, types={"ID": lambda value: value}).read_table("顧客")

        assert result.column("ID") == [1001]
        assert type(result.column("ID")[0]) is int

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
            getattr(_com_excel(tmp_path, handler), method)("PY_T_顧客", [{"ID": 1}])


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
