"""CSV / Excel のデータ領域 API のテスト。"""

from datetime import UTC, datetime
from unittest.mock import patch

import pandas as pd
import pytest

from comken import dry_run
from comken.exceptions import ExcelError, TableError
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel


class TestCSV:
    def test_read_replace_count_and_types(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        frame = pd.DataFrame(
            {
                "id": [1],
                "rate": [1.5],
                "enabled": [True],
                "updated_at": [datetime(2026, 8, 21, 10, 30, tzinfo=UTC)],
                "note": [None],
            }
        )

        with CSV(path) as csv_file:
            csv_file.replace(frame)
            assert csv_file.count() == 1
            read = csv_file.read()
        assert read.loc[0, "id"] == 1
        assert read.loc[0, "rate"] == 1.5
        assert bool(read.loc[0, "enabled"]) is True
        assert read.loc[0, "updated_at"] == "2026-08-21 10:30:00+00:00"
        assert read["note"].isna().tolist() == [True]

    def test_replace_empty_makes_empty_table(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": [1]}))

        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame())

        with CSV(path) as csv_file:
            frame = csv_file.read()
        assert list(frame.columns) == ["id"]
        assert len(frame) == 0

    def test_empty_table_preserves_header_and_dry_run_does_not_save(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame(columns=["id", "name"]))
        with CSV(path) as csv_file:
            assert list(csv_file.read().columns) == ["id", "name"]

        with dry_run(), CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame(columns=["changed"]))
        with CSV(path) as csv_file:
            assert list(csv_file.read().columns) == ["id", "name"]


class TestExcelTable:
    def test_read_replace_count_and_blank(self, tmp_path) -> None:
        path = tmp_path / "data.xlsx"
        frame = pd.DataFrame({"id": [1], "name": [None], "enabled": [True]})

        with Excel(path) as excel:
            table = excel.create_sheet("PY_Users").create_table("PY_T_Users", frame)
            assert table.count() == 1
            # 欠損値は空のセルとして書かれる（NaN や "nan" の文字は入らない）
            assert table._worksheet["B2"].value is None
            assert table.read().to_dict("records") == [{"id": 1, "name": None, "enabled": True}]

        with Excel(path, dtype={"id": str}) as excel:
            assert "PY_Users" in excel.list_sheets()
            read = excel.sheet("PY_Users").table().read()
        assert read["id"].tolist() == ["1"]

    def test_py_sheet_allows_cell_access(self, tmp_path) -> None:
        """``PY_`` のシートでもセルを読み書きできる（表示用・データ用の区別は無い）。"""
        with Excel(tmp_path / "data.xlsx") as excel:
            sheet = excel.create_sheet("PY_Users")
            sheet.write_value("A1", "見出し")

            assert sheet.read_value("A1") == "見出し"

    def test_empty_replace_with_omitted_non_formula_column_raises(self, tmp_path) -> None:
        """``replace()`` で非数式列を省くと、データ欠落を防ぐため ``ExcelError``。"""
        path = tmp_path / "data.xlsx"
        with Excel(path) as excel:
            table = excel.create_sheet("PY_Users").create_table(
                "PY_T_Users",
                pd.DataFrame(
                    [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}], columns=["id", "name"]
                ),
            )
            with pytest.raises(ExcelError) as exc_info:
                table.replace(pd.DataFrame([], columns=["id"]))
            # 省かれた非数式列「name」がエラーに含まれている
            assert "name" in str(exc_info.value)
            # 既存データはそのまま残っている（上書きされていない）
            assert table._worksheet["A2"].value == 1
            assert table._worksheet["B2"].value == "A"

    def test_table_read_ignores_formula_outside_actual_ref(self, tmp_path) -> None:
        path = tmp_path / "bounded.xlsx"
        with Excel(path) as excel:
            table = excel.create_sheet("PY_Users").create_table(
                "PY_T_Users", pd.DataFrame([{"id": 1}], columns=["id"])
            )
            table._worksheet["C2"] = "=1+1"
            with patch.object(excel, "_read_range_with_com") as read_with_com:
                result = table.read()

            assert result.to_dict("records") == [{"id": 1}]
            read_with_com.assert_not_called()

    def test_cached_formula_stays_on_openpyxl(self, tmp_path) -> None:
        path = tmp_path / "cached.xlsx"
        with Excel(path) as excel:
            table = excel.create_sheet("PY_Users").create_table(
                "PY_T_Users", pd.DataFrame([{"id": 1, "total": 2}], columns=["id", "total"])
            )
        with Excel(path) as excel:
            table = excel.sheet("PY_Users").table()
            # openpyxlではキャッシュ付き数式を作れないため、数式本体と
            # 保存済み値の組み合わせをそれぞれ明示して分岐を確認する。
            table._worksheet["B2"] = "=A2*2"
            with (
                patch.object(
                    excel._computed,
                    "_cached_range",
                    return_value=([("id", "total"), (1, 2)], False),
                ),
                patch.object(excel, "_read_range_with_com") as read_with_com,
            ):
                result = table.read()

        assert result.to_dict("records") == [{"id": 1, "total": 2}]
        read_with_com.assert_not_called()

    def test_uncalculated_formula_automatically_reads_only_table_ref_with_com(
        self, tmp_path
    ) -> None:
        path = tmp_path / "uncalculated.xlsx"
        with Excel(path) as excel:
            excel.create_sheet("PY_Users").create_table(
                "PY_T_Users", pd.DataFrame([{"id": 1, "total": "=A2*2"}], columns=["id", "total"])
            )

        with Excel(path) as excel:
            table = excel.sheet("PY_Users").table()
            with patch.object(
                excel,
                "_read_range_with_com",
                return_value=[("id", "total"), (1, 2)],
            ) as read_with_com:
                result = table.read()

        assert result.to_dict("records") == [{"id": 1, "total": 2}]
        read_with_com.assert_called_once_with("PY_Users", 1, 1, 2, 2)

    def test_force_com_reads_only_table_ref(self, tmp_path) -> None:
        path = tmp_path / "forced.xlsx"
        with Excel(path) as excel:
            table = excel.create_sheet("PY_Users").create_table(
                "PY_T_Users", pd.DataFrame([{"id": 1}], columns=["id"])
            )
            with patch.object(
                excel, "_read_range_with_com", return_value=[("id",), (2,)]
            ) as read_with_com:
                result = table.read(force_com=True)

        assert result.to_dict("records") == [{"id": 2}]
        read_with_com.assert_called_once_with("PY_Users", 1, 1, 1, 2)

    def test_unprefixed_sheet_allows_table_read(self, tmp_path) -> None:
        """接頭辞の無いシートの ``table()`` も「読むだけ」なら使える。

        接頭辞の検査は「書き込むとき」だけなので、読み取りはどのシートでもできる。
        テーブルが無いので ``read()`` は「対象が1つに決められない」で止まる。
        """
        with Excel(tmp_path / "dashboard.xlsx") as excel:
            sheet = excel.sheet("Dashboard")

            with pytest.raises(TableError):
                sheet.table().read()

    def test_display_sheet_cell_range_and_format(self, tmp_path) -> None:
        path = tmp_path / "dashboard.xlsx"
        with Excel(path) as excel:
            sheet = excel.sheet("Dashboard")
            sheet.write_range("A1:B2", [["name", "value"], ["sales", 10]])
            sheet.format("A1", bold=True)
            sheet.set_background("A1", "FFFF00")
            sheet.freeze_panes("A2")
            assert sheet.read_range("A1:B2").to_dict("records") == [{"name": "sales", "value": 10}]
            assert sheet.read_used_range() == ("A1", "B2")

    def test_read_column_reads_only_the_given_column(self, tmp_path) -> None:
        path = tmp_path / "dashboard.xlsx"
        with Excel(path) as excel:
            sheet = excel.sheet("Dashboard")
            sheet.write_range(
                "A1:B3",
                [["名前", "値"], ["a", 1], ["b", 2]],
            )
            assert sheet.read_column("B")["値"].tolist() == [1, 2]

    def test_read_column_works_when_the_same_header_repeats_in_other_columns(
        self, tmp_path
    ) -> None:
        """見出しが重複するシートでも、列を1本ずつ指定すれば読める。

        シート全体を read_range/read() すると同名見出しの重複で TableError に
        なるが、read_column は1列だけを見出し付き Table にするので通る。
        """
        path = tmp_path / "concurrent-lessons.xlsx"
        with Excel(path) as excel:
            sheet = excel.sheet("Dashboard")
            sheet.write_range(
                "A1:C3",
                [
                    ["お客様ID", "コーチ", "お客様ID"],
                    [101, "山田", 201],
                    [102, "田中", 202],
                ],
            )

            first_slot = sheet.read_column("A")["お客様ID"].tolist()
            second_slot = sheet.read_column("C")["お客様ID"].tolist()

            assert first_slot == [101, 102]
            assert second_slot == [201, 202]
