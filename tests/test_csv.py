"""CSV API の読み書き・保留・失敗時保護の契約を確認する。"""

from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from comken.exceptions import (
    ComkenFileNotFoundError,
    CSVError,
    InvalidTableInputError,
    TableError,
    UnsupportedFileSuffixError,
)
from comken.toolbox import csv as csv_package
from comken.toolbox.csv import CSV


def _records(frame: pd.DataFrame) -> list[dict]:
    return frame.to_dict("records")


class TestCSV:
    def test_public_api_contains_only_csv(self) -> None:
        assert csv_package.__all__ == ["CSV", "read_text"]
        for removed in ("Csv" + "Reader", "Csv" + "Writer", "Csv" + "Base", "index" + "_files"):
            assert not hasattr(csv_package, removed)

    def test_read_returns_dataframe_with_types_inferred_by_pandas(self, tmp_path) -> None:
        """型は ``pd.read_csv`` と同じく pandas が推測し、空のセルは NaN になる。"""
        path = tmp_path / "data.csv"
        path.write_text("id,name,amount\n0001,山田,100\n2,鈴木,\n", encoding="utf-8-sig")
        with CSV(path) as csv_file:
            frame = csv_file.read()
        assert isinstance(frame, pd.DataFrame)
        assert list(frame.index) == [0, 1]
        assert frame["id"].tolist() == [1, 2]
        assert frame["name"].tolist() == ["山田", "鈴木"]
        assert frame.loc[0, "amount"] == 100
        assert frame["amount"].isna().tolist() == [False, True]

    def test_dtype_keeps_leading_zeros(self, tmp_path) -> None:
        """``dtype=`` は ``pd.read_csv`` にそのまま渡り、先頭のゼロを残せる。"""
        path = tmp_path / "data.csv"
        path.write_text("id,amount\n0001,2\n", encoding="utf-8-sig")
        with CSV(path, dtype={"id": str}) as csv_file:
            assert _records(csv_file.read()) == [{"id": "0001", "amount": 2}]

    def test_auto_reads_cp932(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("名前\n山田\n", encoding="cp932")
        with CSV(path) as csv_file:
            assert csv_file.read()["名前"].tolist() == ["山田"]

    def test_columns_treats_first_row_as_data(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("A001,1000\n", encoding="utf-8-sig")
        with CSV(path, columns=["注文番号", "金額"]) as csv_file:
            frame = csv_file.read()
        assert _records(frame) == [{"注文番号": "A001", "金額": 1000}]

    def test_append_is_saved_only_on_normal_with_exit(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id\n1\n", encoding="utf-8-sig")
        with pytest.raises(RuntimeError), CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": [2]}))
            raise RuntimeError
        with CSV(path) as csv_file:
            assert csv_file.read()["id"].tolist() == [1]
        with CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": [2]}))
        with CSV(path) as csv_file:
            assert csv_file.read()["id"].tolist() == [1, 2]

    def test_append_keeps_existing_values_as_written(self, tmp_path) -> None:
        """全件を書き直す経路でも、既存の行は型の推測を通さずファイルの文字列のまま残す。

        ``read()`` で読んでから書き戻すと ``0001`` → ``1``、``1.50`` → ``1.5``、
        空欄のある整数列 ``1001`` → ``1001.0`` に変わってしまう。
        """
        path = tmp_path / "data.csv"
        # 見出しが ASCII だけで BOM も無いので、末尾へ足すだけの経路は使えず全件を書き直す
        path.write_text("id,rate,code\n0001,1.50,1001\n0002,2.00,\n", encoding="utf-8")
        with CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": ["0003"], "rate": ["3.00"], "code": [1003]}))
        assert path.read_text(encoding="utf-8-sig").splitlines() == [
            "id,rate,code",
            "0001,1.50,1001",
            "0002,2.00,",
            "0003,3.00,1003",
        ]

    def test_append_accepts_columns_in_a_different_order(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id,name\n1,A\n", encoding="utf-8")
        with CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"name": ["B"], "id": [2]}))
        assert path.read_text(encoding="utf-8-sig").splitlines() == ["id,name", "1,A", "2,B"]

    def test_replace_writes_dataframe(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": [1]}))
        with CSV(path) as csv_file:
            assert _records(csv_file.read()) == [{"id": 1}]

    def test_nan_is_written_as_an_empty_cell(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": ["A", "B"], "memo": ["x", None]}))
        assert path.read_text(encoding="utf-8-sig").splitlines() == ["id,memo", "A,x", "B,"]

    def test_index_is_not_written(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        frame = pd.DataFrame({"id": [1, 2]}, index=[10, 20])
        with CSV(path) as csv_file:
            csv_file.replace(frame)
        assert path.read_text(encoding="utf-8-sig").splitlines() == ["id", "1", "2"]

    @pytest.mark.parametrize("value", [[{"id": "1"}], {"id": "1"}, None])
    def test_write_rejects_values_other_than_dataframe(self, tmp_path, value) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id\n1\n", encoding="utf-8-sig")
        with CSV(path) as csv_file:
            with pytest.raises(InvalidTableInputError, match="DataFrame"):
                csv_file.replace(value)
            with pytest.raises(InvalidTableInputError, match="DataFrame"):
                csv_file.append(value)

    @pytest.mark.parametrize("columns", [["id", "id"], ["id", ""]])
    def test_replace_rejects_duplicate_or_empty_column_names(self, tmp_path, columns) -> None:
        """書いたファイルが次に読めなくならないよう、書く時点で止める。"""
        path = tmp_path / "data.csv"
        with pytest.raises(TableError), CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame([[1, 2]], columns=columns))
        assert not path.exists()

    def test_rejects_non_csv_suffix(self, tmp_path) -> None:
        with pytest.raises(UnsupportedFileSuffixError):
            CSV(tmp_path / "data.txt")

    def test_auto_reads_utf8_bom_without_bom_in_header(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id,name\n1,山田\n", encoding="utf-8-sig")
        with CSV(path) as csv_file:
            assert list(csv_file.read().columns) == ["id", "name"]

    def test_auto_rejects_unknown_encoding_with_csv_exception(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_bytes(b"\x81\x20\x81\x20")
        with pytest.raises(CSVError), CSV(path) as csv_file:
            csv_file.read()

    def test_headerless_rejects_rows_with_too_many_columns(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("A001,1000,山田\n", encoding="utf-8-sig")
        with (
            pytest.raises(CSVError, match="1行目"),
            CSV(path, columns=["id", "amount"]) as csv_file,
        ):
            csv_file.read()

    def test_read_only_rejects_replace_and_does_not_save(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id\nold\n", encoding="utf-8-sig")
        with pytest.raises(TableError), CSV(path, read_only=True) as csv_file:
            csv_file.replace(pd.DataFrame({"id": ["new"]}))
        with CSV(path) as csv_file:
            assert csv_file.read()["id"].tolist() == ["old"]

    def test_dry_run_does_not_save(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id\nold\n", encoding="utf-8-sig")
        with CSV(path, dry_run=True) as csv_file:
            csv_file.replace(pd.DataFrame({"id": ["new"]}))
            assert csv_file.read()["id"].tolist() == ["new"]
            csv_file.save()
        with CSV(path) as csv_file:
            assert csv_file.read()["id"].tolist() == ["old"]

    def test_pending_read_is_visible_before_save(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": ["1"]}))
            assert _records(csv_file.read()) == [{"id": 1}]
            assert not path.exists()

    def test_pending_read_has_the_same_types_as_after_saving(self, tmp_path) -> None:
        """保存前に読んでも、保存してから読み直したときと同じ型になる。"""
        path = tmp_path / "data.csv"
        frame = pd.DataFrame({"id": ["0001"], "amount": ["100"]})
        with CSV(path, dtype={"id": str}) as csv_file:
            csv_file.replace(frame)
            before_save = csv_file.read()
        with CSV(path, dtype={"id": str}) as csv_file:
            after_save = csv_file.read()
        pd.testing.assert_frame_equal(before_save, after_save)
        assert _records(after_save) == [{"id": "0001", "amount": 100}]

    def test_pending_read_returns_a_copy(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": [1]}))
            frame = csv_file.read()
            frame.loc[0, "id"] = 99
            assert csv_file.read()["id"].tolist() == [1]

    def test_append_requires_matching_columns(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id,name\n1,A\n", encoding="utf-8-sig")
        with pytest.raises(TableError), CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": [2]}))

    def test_append_rejects_extra_columns(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id\n1\n", encoding="utf-8-sig")
        with pytest.raises(TableError), CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": [2], "name": ["A"]}))

    def test_save_writes_header_and_creates_parent(self, tmp_path) -> None:
        path = tmp_path / "nested" / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": [1]}))
            csv_file.save()
        assert path.read_text(encoding="utf-8-sig") == "id\n1\n"

    def test_write_uses_crlf_like_the_csv_module(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": [1]}))
        assert path.read_bytes() == b"\xef\xbb\xbfid\r\n1\r\n"

    def test_write_failure_preserves_existing_file(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        original = "id\nold\n"
        path.write_text(original, encoding="utf-8-sig")
        with (
            patch.object(Path, "write_bytes", side_effect=OSError("write failed")),
            pytest.raises(OSError, match="write failed"),
            CSV(path) as csv_file,
        ):
            csv_file.replace(pd.DataFrame({"id": ["new"]}))
            csv_file.save()
        assert path.read_text(encoding="utf-8-sig") == original

    @pytest.mark.parametrize("text", ["id,\n1,A\n", "id,id\n1,2\n", "id,id\n"])
    def test_rejects_invalid_headers(self, tmp_path, text) -> None:
        """``pd.read_csv`` は重複した見出しを ``id.1`` と黙って直すので、その前に止める。"""
        path = tmp_path / "data.csv"
        path.write_text(text, encoding="utf-8-sig")
        with pytest.raises(CSVError), CSV(path) as csv_file:
            csv_file.read()

    def test_rejects_invalid_columns_argument(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("1,A\n", encoding="utf-8-sig")
        with pytest.raises(CSVError), CSV(path, columns=["id", "id"]) as csv_file:
            csv_file.read()

    @pytest.mark.parametrize("text", ["id,name\n1\n", "id,name\n1,A,extra\n"])
    def test_rejects_wrong_data_width(self, tmp_path, text) -> None:
        """``pd.read_csv`` は列が足りない行を NaN で埋めるので、その前に止める。"""
        path = tmp_path / "data.csv"
        path.write_text(text, encoding="utf-8-sig")
        with pytest.raises(CSVError, match="2行目"), CSV(path) as csv_file:
            csv_file.read()

    def test_read_skips_only_completely_blank_lines(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id,name\n\n1,a\n", encoding="utf-8-sig")
        with CSV(path) as csv_file:
            assert _records(csv_file.read()) == [{"id": 1, "name": "a"}]

    def test_read_reports_separator_only_row_as_data(self, tmp_path) -> None:
        """区切りのある行は空行ではないので、列数が違うときはエラーになる。"""
        path = tmp_path / "data.csv"
        path.write_text("id,name\n\n,,\n", encoding="utf-8-sig")
        with pytest.raises(CSVError, match="3行目"), CSV(path) as csv_file:
            csv_file.read()

    def test_read_keeps_file_line_number_after_blank_line(self, tmp_path) -> None:
        """空行を飛ばしてもエラーの行番号はファイル上の行番号のまま。"""
        path = tmp_path / "data.csv"
        path.write_text("id,name\n1,a\n\n2\n", encoding="utf-8-sig")
        with pytest.raises(CSVError, match="4行目"), CSV(path) as csv_file:
            csv_file.read()

    def test_header_only_file_reads_as_empty_dataframe(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id,name\n", encoding="utf-8-sig")
        with CSV(path) as csv_file:
            frame = csv_file.read()
        assert list(frame.columns) == ["id", "name"]
        assert len(frame) == 0

    def test_missing_and_zero_byte_have_dedicated_errors(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        with pytest.raises(ComkenFileNotFoundError), CSV(path) as csv_file:
            csv_file.read()
        path.touch()
        with pytest.raises(CSVError), CSV(path) as csv_file:
            csv_file.read()
        with CSV(path, columns=["id"]) as csv_file:
            frame = csv_file.read()
        assert list(frame.columns) == ["id"]
        assert len(frame) == 0

    def test_utf8_bom_only_has_missing_header_error(self, tmp_path) -> None:
        path = tmp_path / "bom_only.csv"
        path.write_bytes(b"\xef\xbb\xbf")
        with pytest.raises(CSVError), CSV(path) as csv_file:
            csv_file.read()

    def test_replace_empty_preserves_columns_or_requires_them(self, tmp_path) -> None:
        existing = tmp_path / "existing.csv"
        existing.write_text("id\n1\n", encoding="utf-8-sig")
        with CSV(existing) as csv_file:
            csv_file.replace(pd.DataFrame())
        assert existing.read_text(encoding="utf-8-sig") == "id\n"
        with pytest.raises(CSVError), CSV(tmp_path / "new.csv") as csv_file:
            csv_file.replace(pd.DataFrame())

    def test_count_returns_number_of_rows(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id\n1\n2\n", encoding="utf-8-sig")
        with CSV(path) as csv_file:
            assert csv_file.count() == 2
            csv_file.append(pd.DataFrame({"id": [3]}))
            assert csv_file.count() == 3

    def test_read_outside_with_block_raises_table_not_open_error(self, tmp_path) -> None:
        path = tmp_path / "data.csv"
        path.write_text("id\n1\n", encoding="utf-8-sig")
        with pytest.raises(TableError, match="CSV"):
            CSV(path).read()
        with pytest.raises(TableError, match="CSV"):
            CSV(path).replace(pd.DataFrame({"id": [1]}))
        with pytest.raises(TableError, match="CSV"):
            CSV(path).append(pd.DataFrame({"id": [1]}))
        with pytest.raises(TableError, match="CSV"):
            CSV(path).save()
        with pytest.raises(TableError, match="CSV"):
            CSV(path).count()

    def test_append_preserves_cp932_encoding(self, tmp_path) -> None:
        """CP932 の既存ファイルに追記しても CP932 のまま（BOM を付けない）。"""
        path = tmp_path / "history.csv"
        path.write_text("日付,備考\n2024-01-01,初期データ\n", encoding="cp932")
        with CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"日付": ["2024-01-02"], "備考": ["追記"]}))
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        decoded = raw.decode("cp932")
        assert "初期データ" in decoded
        assert "追記" in decoded

    def test_append_preserves_utf8_bom(self, tmp_path) -> None:
        """UTF-8 BOM 付きの既存ファイルは BOM 付きのままで書き戻される。"""
        path = tmp_path / "data.csv"
        path.write_text("id,name\n1,山田\n", encoding="utf-8-sig")
        with CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": [2], "name": ["鈴木"]}))
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        assert raw.decode("utf-8-sig").splitlines()[0] == "id,name"
        assert "鈴木" in raw.decode("utf-8-sig")

    def test_append_preserves_utf8_without_bom(self, tmp_path) -> None:
        """BOM なし UTF-8 の既存ファイルは BOM を付けずに書き戻される。"""
        path = tmp_path / "data.csv"
        path.write_text("id,name\n1,山田\n", encoding="utf-8")
        with CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": [2], "name": ["鈴木"]}))
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert "鈴木" in raw.decode("utf-8")

    def test_replace_preserves_cp932_encoding(self, tmp_path) -> None:
        """``replace()`` も CP932 を保つ。"""
        path = tmp_path / "history.csv"
        path.write_text("日付,備考\n2024-01-01,初期データ\n", encoding="cp932")
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"日付": ["2024-02-01"], "備考": ["置き換え"]}))
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        decoded = raw.decode("cp932")
        assert "初期データ" not in decoded
        assert "置き換え" in decoded

    def test_new_file_written_with_utf8_bom(self, tmp_path) -> None:
        """新規ファイルは既定通り UTF-8 BOM 付きで書き出される。"""
        path = tmp_path / "new.csv"
        with CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"id": [1], "name": ["山田"]}))
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        assert path.read_text(encoding="utf-8-sig").splitlines()[0] == "id,name"

    def test_ascii_only_existing_file_falls_back_to_utf8_sig(self, tmp_path) -> None:
        """ASCII だけの既存ファイルに日本語を足すと、判定不能として ``utf-8-sig`` で書く。"""
        path = tmp_path / "ascii.csv"
        path.write_text("id,value\n1,A\n", encoding="utf-8")
        with CSV(path) as csv_file:
            csv_file.append(pd.DataFrame({"id": [2], "value": ["B"]}))
            csv_file.append(pd.DataFrame({"id": [3], "value": ["山田"]}))
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        assert "山田" in raw.decode("utf-8-sig")

    def test_cp932_file_unrepresentable_char_raises_and_preserves_file(self, tmp_path) -> None:
        """CP932 既存ファイルに表せない文字（絵文字）を書くと例外、ファイルは無傷。"""
        path = tmp_path / "history.csv"
        original_bytes = "日付,備考\n2024-01-01,初期データ\n".encode("cp932")
        path.write_bytes(original_bytes)
        before = path.read_bytes()
        with (
            pytest.raises(InvalidTableInputError, match="cp932"),
            CSV(path) as csv_file,
        ):
            csv_file.append(pd.DataFrame({"日付": ["2024-01-02"], "備考": ["絵文字😀"]}))
        assert path.read_bytes() == before

    def test_replace_unrepresentable_char_raises_and_preserves_file(self, tmp_path) -> None:
        """全件を書き直す経路でも、表せない文字があれば元のファイルは無傷。"""
        path = tmp_path / "data.csv"
        path.write_bytes("日付\n2024-01-01\n".encode("cp932"))
        before = path.read_bytes()
        with pytest.raises(InvalidTableInputError, match="cp932"), CSV(path) as csv_file:
            csv_file.replace(pd.DataFrame({"日付": ["絵文字😀"]}))
        assert path.read_bytes() == before

    def test_explicit_encoding_overrides_preservation(self, tmp_path) -> None:
        """``encoding=`` 明示時はその指定が最優先（既存ファイルの文字コードと無関係）。"""
        path = tmp_path / "data.csv"
        path.write_text("id\n1\n", encoding="cp932")
        with CSV(path, encoding="utf-8-sig") as csv_file:
            csv_file.append(pd.DataFrame({"id": [2]}))
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")

    def test_explicit_encoding_on_new_file(self, tmp_path) -> None:
        """新規ファイルでも ``encoding=`` 明示はそのまま使われる。"""
        path = tmp_path / "new.csv"
        with CSV(path, encoding="cp932") as csv_file:
            csv_file.replace(pd.DataFrame({"id": [1], "name": ["山田"]}))
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert "山田" in raw.decode("cp932")
