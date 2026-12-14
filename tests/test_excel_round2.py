"""想定業務 2 周目で見つかった Excel まわりのテスト。"""

from __future__ import annotations

import logging
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook
from openpyxl.worksheet.table import Table as OpenPyXLTable

from comken.core.files import unzip
from comken.core.table import Table
from comken.exceptions import ExcelError, SheetNotFoundError, TableError
from comken.runtime import dry_run
from comken.toolbox.excel import Excel


def _book_with_table(path: Path) -> None:
    with Excel(path) as excel:
        excel.create_sheet("PY_顧客").create_table(
            "PY_T_顧客", Table(["顧客番号", "氏名"], [{"顧客番号": 1, "氏名": "山田"}])
        )


class TestAppendUnknownColumn:
    """追記で表に無い列を黙って捨てない（綴りを間違えた列の値が消えるため）。"""

    def test_extra_column_stops_and_keeps_table(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _book_with_table(path)

        with Excel(path) as excel, pytest.raises(ExcelError, match="備考"):
            excel.append_table("PY_T_顧客", {"顧客番号": 2, "氏名": "佐藤", "備考": "至急"})

        with Excel(path, read_only=True) as excel:
            assert len(excel.read_table("PY_T_顧客")) == 1

    def test_misspelled_column_is_named(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _book_with_table(path)

        with Excel(path) as excel, pytest.raises(ExcelError, match="しめい"):
            excel.append_table("PY_T_顧客", {"顧客番号": 2, "しめい": "佐藤"})


class TestTableNotUnique:
    def test_sheet_without_table_says_so(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.create_sheet("PY_空")
            with pytest.raises(TableError, match="テーブルがありません"):
                excel.sheet("PY_空").table().read()

    def test_sheet_with_two_tables_lists_names(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.title = "一覧"
        for row in (["a"], [1], [None], ["b"], [2]):
            sheet.append(row)
        sheet.add_table(OpenPyXLTable(displayName="表1", ref="A1:A2"))
        sheet.add_table(OpenPyXLTable(displayName="表2", ref="A4:A5"))
        workbook.save(path)

        with Excel(path, read_only=True) as excel, pytest.raises(TableError) as caught:
            excel.sheet("一覧").table().read()

        assert "['表1', '表2']" in str(caught.value)


class TestSheetName:
    @pytest.mark.parametrize("name", ["PY_東京/大阪", "PY_a:b", "PY_[至急]"])
    def test_forbidden_characters(self, tmp_path, name: str) -> None:
        with (
            Excel(tmp_path / "book.xlsx") as excel,
            pytest.raises(ExcelError, match="使えない文字"),
        ):
            excel.create_sheet(name)

    def test_longer_than_31_characters(self, tmp_path) -> None:
        with Excel(tmp_path / "book.xlsx") as excel:
            excel.create_sheet("PY_" + "あ" * 28)  # ちょうど 31 文字は通る
            with pytest.raises(ExcelError, match="32 文字"):
                excel.create_sheet("PY_" + "い" * 29)


class TestBrokenBook:
    @pytest.mark.parametrize("read_only", [True, False])
    def test_not_an_excel_file(self, tmp_path, read_only: bool) -> None:
        path = tmp_path / "中身はCSV.xlsx"
        path.write_text("a,b\n1,2\n", encoding="utf-8")

        with (
            pytest.raises(ExcelError, match="Excel のファイルとして開けません"),
            Excel(path, read_only=read_only) as excel,
        ):
            excel.read("Sheet1")


class TestExcelIterRows:
    def _make(self, path: Path) -> None:
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.title = "明細"
        sheet.append(["番号", "金額"])
        sheet.append([1, 100])
        sheet.append([None, None])
        sheet.append([2, None])
        workbook.save(path)

    def test_streams_without_loading_whole_book(self, tmp_path) -> None:
        """sheet() を通さないので、ブック全体（通常の Workbook）を読み込まない。"""
        path = tmp_path / "big.xlsx"
        self._make(path)

        with Excel(path, read_only=True) as excel:
            rows = list(excel.iter_rows("明細"))
            assert excel._workbook is None

        assert rows == [{"番号": 1, "金額": 100}, {"番号": 2, "金額": ""}]

    def test_same_rows_as_sheet_iter_rows(self, tmp_path) -> None:
        path = tmp_path / "big.xlsx"
        self._make(path)

        with Excel(path, read_only=True) as excel:
            assert list(excel.iter_rows("明細")) == list(excel.sheet("明細").iter_rows())

    def test_missing_sheet(self, tmp_path) -> None:
        path = tmp_path / "big.xlsx"
        self._make(path)

        with Excel(path, read_only=True) as excel, pytest.raises(SheetNotFoundError):
            excel.iter_rows("無いシート")


def test_unzip_checks_zip_exists_even_in_dry_run(tmp_path, caplog) -> None:
    with dry_run(), pytest.raises(FileNotFoundError, match="zip が見つかりません"):
        unzip(tmp_path / "無い.zip")

    src = tmp_path / "ある.zip"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("a.txt", "a")
    with caplog.at_level(logging.INFO), dry_run():
        dst = unzip(src)
    assert not dst.exists()
