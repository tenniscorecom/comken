"""想定業務 3 周目で見つけた Excel の不具合の回帰テスト（docs/HISTORY.md 75 章）。"""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from comken.core.table import Table
from comken.exceptions import ExcelError, InvalidColumnError
from comken.toolbox.excel import Excel


def _table(*amounts: int) -> Table:
    return Table(["番号", "金額"], [{"番号": i, "金額": a} for i, a in enumerate(amounts, 1)])


def _book_with_formula(path: Path) -> None:
    with Excel(path) as excel:
        excel.write("PY_S", "PY_T_A", _table(100))
        excel.sheet("PY_S").write_value("B2", "=A2*2")


def _cells(path: Path) -> list[tuple[object, ...]]:
    workbook = load_workbook(path)
    try:
        return list(workbook["PY_S"].iter_rows(values_only=True))
    finally:
        workbook.close()


class TestReadAndWriteInOneSession:
    @pytest.mark.parametrize("local_copy", [False, True])
    def test_read_then_write_then_read(self, tmp_path, local_copy) -> None:
        """読んで、直して、保存して、また読める（自分が開いたファイルで保存に失敗しない）。"""
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.write("PY_S", "PY_T_A", _table(1))

        with Excel(path, local_copy=local_copy) as excel:
            assert excel.read("PY_S").column("金額") == [1]
            excel.write("PY_S", "PY_T_A", _table(2))
            excel.save()
            assert excel.read("PY_S").column("金額") == [2]
            excel.write("PY_S2", "PY_T_B", _table(3))
            excel.save()
            assert excel.read("PY_S2").column("金額") == [3]

    def test_read_only_book_leaves_no_working_copy(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "temp"))
        (tmp_path / "temp").mkdir()
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.write("PY_S", "PY_T_A", _table(1))
        path.chmod(stat.S_IREAD)

        with Excel(path, read_only=True, local_copy=True) as excel:
            excel.read("PY_S")

        assert list((tmp_path / "temp").iterdir()) == []


class TestTablesOnOneSheet:
    def test_second_table_does_not_overwrite_the_first(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.write("PY_S", "PY_T_A", _table(1, 2))
            with pytest.raises(ExcelError, match="PY_T_A"):
                excel.write("PY_S", "PY_T_B", _table(9))

        assert _cells(path) == [("番号", "金額"), (1, 1), (2, 2)]

    def test_growing_table_stops_before_the_table_below(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            sheet = excel.sheet("PY_S")
            sheet.create_table("PY_T_A", _table(1))
            sheet.create_table("PY_T_B", _table(9), "A4")
            with pytest.raises(ExcelError, match="PY_T_B"):
                sheet.table("PY_T_A").replace(_table(1, 2, 3))

        assert _cells(path)[3:] == [("番号", "金額"), (1, 9)]

    def test_tables_side_by_side(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            sheet = excel.sheet("PY_S")
            sheet.create_table("PY_T_A", _table(1, 2))
            sheet.create_table("PY_T_B", _table(9), "C1")

        assert _cells(path)[1] == (1, 1, 1, 9)


class TestReplaceAndAppend:
    def test_filter_range_follows_the_table(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        for amounts in ((1, 2, 3), (1,), (1, 2, 3, 4, 5)):
            with Excel(path) as excel:
                excel.write("PY_S", "PY_T_A", _table(*amounts))

            with zipfile.ZipFile(path) as archive:
                xml = archive.read("xl/tables/table1.xml").decode()
            assert xml.count(f'ref="A1:B{len(amounts) + 1}"') == 2

    def test_append_after_zero_rows_leaves_no_blank_row(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _book_with_formula(path)
        with Excel(path) as excel:
            excel.replace_table("PY_T_A", Table(["番号"], []))
            excel.append_table("PY_T_A", {"番号": 5})

        assert _cells(path) == [("番号", "金額"), (5, "=A2*2")]

    def test_formula_value_in_later_row_is_not_dropped(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        _book_with_formula(path)
        with Excel(path) as excel, pytest.raises(ExcelError, match="数式"):
            excel.append_table("PY_T_A", [{"番号": 2}, {"番号": 3, "金額": 999}])

    def test_missing_column_says_it_is_missing(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.write("PY_S", "PY_T_A", _table(1))
            with pytest.raises(ExcelError, match="足りません: 金額"):
                excel.replace_table("PY_T_A", Table(["番号"], [{"番号": 1}]))


class TestHeaders:
    def test_numeric_header_is_str_like_read_range(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        workbook = Workbook()
        workbook.active.append(["商品", 2026])
        workbook.active.append(["A", 10])
        workbook.save(path)

        with Excel(path, read_only=True) as excel:
            assert excel.read("Sheet").to_rows() == [{"商品": "A", "2026": 10}]

    def test_read_column_rejects_cell_reference(self, tmp_path) -> None:
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.write("PY_S", "PY_T_A", _table(1))
            with pytest.raises(InvalidColumnError):
                excel.sheet("PY_S").read_column("A1")
