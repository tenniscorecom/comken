"""接頭辞（``PY_`` / ``PY_T_``）を自分で書く運用の契約テスト。

- 書き込み系（``create_data_sheet`` / ``data_sheet`` / ``create_table`` / ``write``）
  は接頭辞必須。無いまま呼ぶと ``ExcelError`` で止まり、メッセージには
  そのまま書き写せる正しい書き方が出る
- 読むだけなら接頭辞は不要。ODBC や人が作った表も ``table(名前)`` で読める
- 接頭辞は comken が補わない。渡した文字列がそのまま Excel 上の名前になる
"""

from pathlib import Path

import pytest
from openpyxl import Workbook
from openpyxl.worksheet.table import Table as OpenPyXLTable

from comken.core.table import Table
from comken.exceptions import ExcelError
from comken.toolbox.excel import Excel


def _make_unprefixed_table_book(path: Path, *, sheet_name: str = "Sheet1") -> None:
    """接頭辞無しの表示用シートと Excel テーブルを持つブックを作る。

    ODBC や人が作った表と同じ形（``PY_`` も ``PY_T_`` も無い）を作る。
    """
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_name
    worksheet["A1"] = "ID"
    worksheet["B1"] = "名前"
    worksheet["A2"] = "001"
    worksheet["B2"] = "山田"
    worksheet.add_table(OpenPyXLTable(displayName="クエリ1", ref="A1:B2"))
    workbook.save(path)


class TestPrefixIsRequiredForWriting:
    """接頭辞無しの書き込みは ``ExcelError``。メッセージに正しい書き方が出る。"""

    def test_create_data_sheet_without_prefix_raises(self, tmp_path) -> None:
        """接頭辞無しの ``create_data_sheet`` は止まり、正しい書き方を示す。"""
        with Excel(tmp_path / "book.xlsx") as excel, pytest.raises(ExcelError) as caught:
            excel.create_data_sheet("顧客")

        message = str(caught.value)
        assert "PY_ で始まっていません" in message
        assert 'create_data_sheet("PY_顧客")' in message

    def test_data_sheet_without_prefix_raises(self, tmp_path) -> None:
        """接頭辞無しの ``data_sheet`` は止まり、正しい書き方を示す。"""
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.create_data_sheet("PY_顧客")

        with Excel(path, read_only=True) as excel, pytest.raises(ExcelError) as caught:
            excel.data_sheet("顧客")

        message = str(caught.value)
        assert "PY_ で始まっていません" in message
        assert 'data_sheet("PY_顧客")' in message

    def test_create_table_without_prefix_raises(self, tmp_path) -> None:
        """接頭辞無しの ``create_table`` は止まり、正しい書き方を示す。"""
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            sheet = excel.create_data_sheet("PY_顧客")
            with pytest.raises(ExcelError) as caught:
                sheet.create_table("顧客", Table(["ID"], [{"ID": "001"}]))

        message = str(caught.value)
        assert "PY_T_ で始まっていません" in message
        assert 'create_table("PY_T_顧客", table)' in message

    def test_write_without_sheet_prefix_raises(self, tmp_path) -> None:
        """接頭辞無しのシート名での ``write`` は止まり、正しい書き方を示す。"""
        with Excel(tmp_path / "book.xlsx") as excel, pytest.raises(ExcelError) as caught:
            excel.write("顧客", "PY_T_顧客", Table(["ID"], [{"ID": "001"}]))

        message = str(caught.value)
        assert "PY_ で始まっていません" in message
        assert 'write("PY_顧客", "PY_T_顧客", table)' in message

    def test_write_without_table_prefix_raises(self, tmp_path) -> None:
        """接頭辞無しのテーブル名での ``write`` は止まり、正しい書き方を示す。"""
        with Excel(tmp_path / "book.xlsx") as excel, pytest.raises(ExcelError) as caught:
            excel.write("PY_顧客", "顧客", Table(["ID"], [{"ID": "001"}]))

        message = str(caught.value)
        assert "PY_T_ で始まっていません" in message
        assert 'write("PY_顧客", "PY_T_顧客", table)' in message


class TestUnprefixedTableIsReadable:
    """読むだけなら接頭辞は不要。"""

    def test_reads_table_without_prefix_on_display_sheet(self, tmp_path) -> None:
        """接頭辞無しの表を ``sheet("Sheet1").table("クエリ1")`` で読める。"""
        path = tmp_path / "book.xlsx"
        _make_unprefixed_table_book(path)

        with Excel(path, read_only=True) as excel:
            table = excel.sheet("Sheet1").table("クエリ1")
            rows = table.read()

        assert rows.to_rows() == [{"ID": "001", "名前": "山田"}]

    def test_replace_without_prefix_raises_and_leaves_file_unchanged(self, tmp_path) -> None:
        """接頭辞無しの表への ``replace`` は止まり、ファイルは変わらない。"""
        path = tmp_path / "book.xlsx"
        _make_unprefixed_table_book(path)
        original = path.read_bytes()

        def replace_foreign_table() -> None:
            # 例外が with を抜けて「保存しない」経路を通すよう、内側の with を残す。
            with Excel(path) as excel:
                excel.sheet("Sheet1").table("クエリ1").replace([{"ID": "002", "名前": "佐藤"}])

        with pytest.raises(ExcelError) as caught:
            replace_foreign_table()

        assert "PY_ で始まっていません" in str(caught.value)
        assert path.read_bytes() == original

    def test_append_without_prefix_raises_and_leaves_file_unchanged(self, tmp_path) -> None:
        """接頭辞無しの表への ``append`` は止まり、ファイルは変わらない。"""
        path = tmp_path / "book.xlsx"
        _make_unprefixed_table_book(path)
        original = path.read_bytes()

        def append_foreign_table() -> None:
            with Excel(path) as excel:
                excel.sheet("Sheet1").table("クエリ1").append({"ID": "002", "名前": "佐藤"})

        with pytest.raises(ExcelError) as caught:
            append_foreign_table()

        assert "PY_ で始まっていません" in str(caught.value)
        assert path.read_bytes() == original

    def test_replace_on_data_sheet_without_table_prefix_raises(self, tmp_path) -> None:
        """シート名が接頭辞付きでも、テーブル名が接頭辞無しなら止まる。

        シート側を先に確かめるため、テーブル名のメッセージは
        シート名が正しいときだけ出る。
        """
        path = tmp_path / "book.xlsx"
        _make_unprefixed_table_book(path, sheet_name="PY_顧客")
        original = path.read_bytes()

        def replace_foreign_table() -> None:
            with Excel(path) as excel:
                excel.data_sheet("PY_顧客").table("クエリ1").replace([{"ID": "002"}])

        with pytest.raises(ExcelError) as caught:
            replace_foreign_table()

        assert "PY_T_ で始まっていません" in str(caught.value)
        assert path.read_bytes() == original


class TestNamesAreUsedAsGiven:
    """接頭辞は comken が補わない。渡した文字列がそのまま Excel 上の名前になる。"""

    def test_write_creates_sheet_and_table_with_the_given_names(self, tmp_path) -> None:
        """``write`` したシート名とテーブル名は、渡した文字列そのもの。"""
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.write(
                "PY_顧客", "PY_T_顧客", Table(["ID", "名前"], [{"ID": "001", "名前": "山田"}])
            )

        with Excel(path, read_only=True) as excel:
            assert excel.list_data_sheets() == ["PY_顧客"]
            sheet = excel.sheet("PY_顧客")
            assert list(sheet._worksheet.tables) == ["PY_T_顧客"]
            assert sheet.table("PY_T_顧客").read().to_rows() == [{"ID": "001", "名前": "山田"}]

    def test_create_data_sheet_uses_the_name_as_given(self, tmp_path) -> None:
        """``create_data_sheet`` は渡した名前 그대로のシートを作る（重ねない）。"""
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.create_data_sheet("PY_顧客")

        with Excel(path, read_only=True) as excel:
            assert excel.list_sheets() == ["Sheet", "PY_顧客"]

    def test_create_table_uses_the_name_as_given(self, tmp_path) -> None:
        """``create_table`` は渡した名前 그대로のテーブルを作る（重ねない）。"""
        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            sheet = excel.create_data_sheet("PY_顧客")
            sheet.create_table("PY_T_顧客", Table(["ID"], [{"ID": "001"}]))

        with Excel(path, read_only=True) as excel:
            sheet = excel.data_sheet("PY_顧客")
            assert list(sheet._worksheet.tables) == ["PY_T_顧客"]
