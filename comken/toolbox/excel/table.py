"""comken/toolbox/excel/table.py — Excel のテーブルを操作する。"""

# Excel を TYPE_CHECKING 内だけで import して注釈に使うため、注釈の評価を遅延する。
from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from openpyxl.formula.translate import Translator
from openpyxl.utils.cell import range_boundaries
from openpyxl.worksheet.worksheet import Worksheet

from comken.core.table.model import Table
from comken.core.types import TypeMap, Value
from comken.exceptions import ExcelError, InvalidTableInputError, TableError

if TYPE_CHECKING:
    from comken.toolbox.excel.workbook import Excel


logger = logging.getLogger(__name__)


def table_not_unique_error(sheet_name: str, table_names: list[str]) -> TableError:
    """``TableError`` の「対象テーブルを一意に決められない」文言。

    ``name`` 指定が無いとき、シートのテーブルが 0 個なら対象が無く、
    複数なら選ぶ手段が無いため止める。0 個と複数では直し方が違うので文言を分ける。
    """
    if not table_names:
        return TableError(
            f"シート「{sheet_name}」に Excel のテーブルがありません。\n"
            "対処: 表の範囲を選んで［挿入］→［テーブル］でテーブルにするか、"
            "テーブルでない表は excel.read(シート名) で読んでください。"
        )
    return TableError(
        f"シート「{sheet_name}」にテーブルが複数あるので、どれか決められません: {table_names}\n"
        '対処: table("テーブル名") のように名前を指定してください。'
    )


def _empty_columns_error() -> TableError:
    """``TableError`` の「Table に列が無い」文言。"""
    return TableError(
        "列のないTableはExcelテーブルにできません。"
        "\n対処: 対象が読み取り専用でないか、指定したテーブル名が正しいか確認してください。"
        "Table.columns に1つ以上の列名を指定してください。"
    )


def _empty_excel_table_message(sheet_name: str, reason: str) -> str:
    """``ExcelError`` の「Excel テーブル定義はあるが1行も読めない」文言。"""
    return f"Excel テーブル「{sheet_name}」が空です: {reason}"


def _empty_header_message(columns: list[int]) -> str:
    """``ExcelError`` の「見出し行の空セル」文言。"""
    return (
        f"ヘッダー行に空のセルがあります。列番号: {columns}\n"
        "Excelの1行目（ヘッダー行）を確認してください。"
        "\n対処: Excel の1行目（見出し行）の空欄を直す。"
        "テーブル定義範囲が狭すぎないか、別のシートの表と取り違えていないか確認してください。"
    )


def _duplicate_header_message(headers: object) -> str:
    """``ExcelError`` の「見出しの重複」文言。"""
    return (
        f"ヘッダー行に同じ見出しがあります: {headers}\n"
        "Excelの見出し名を重複しない名前に変更してください。"
        "\n対処: Excel の1行目（見出し行）の重複を直す。"
        "テーブル定義範囲が狭すぎないか、別のシートの表と取り違えていないか確認してください。"
    )


def _table_formula_overwrite_error(table_name: str, locations: list[str]) -> ExcelError:
    """``ExcelError`` の「テーブル内の数式セルを値で潰そうとした」文言。"""
    sample = ", ".join(locations[:3])
    suffix = "" if len(locations) <= 3 else f" 他 {len(locations) - 3} 件"
    return ExcelError(
        f"Excel テーブル「{table_name}」に数式セルがあります: {sample}{suffix}\n"
        "replace()/append() は既定で数式を値で潰しません。"
        "数式を保持する場合は replace のあとに該当セルへ書き戻す、"
        "または allow_formula_overwrite=True で意図的な上書きを明示してください。"
        "\n対処: 数式を保持したい場合は、replace() のあとに該当セルへ"
        "元の数式を書き戻してください。"
        "意図的に値で潰してよいときだけ allow_formula_overwrite=True を渡してください。"
    )


def _table_column_mismatch_error(table_name: str, missing: list[str]) -> ExcelError:
    """``ExcelError`` の「Table の列が見出しと一致しない」文言。"""
    sample = ", ".join(str(name) for name in missing)
    return ExcelError(
        f"Excel テーブル「{table_name}」の見出しに無い列名が Table に含まれています: {sample}\n"
        "replace()/append() は既存の見出しと名前で対応付けます。"
        "既存の見出しと一致するように Table の列を修正してください。"
        "\n対処: 既存の見出しと一致するように渡す Table の列を修正してください。"
        "数式で参照される列は渡さない（「金額」のように計算で決まる列を"
        "Table に含めない、または数式を保持する前提の列として残してください）。"
    )


def table_from_rows(rows: Sequence[tuple[Any, ...]], types: TypeMap, label: str) -> Table:
    """テーブル範囲の行（1行目が見出し）から ``Table`` を作る。

    ``ExcelTable.read`` と ``Excel.read_table`` の COM 経路が使う。エンジンが違っても
    同じ規則で ``Table`` にするため、ここに 1 か所にまとめる。

    - 見出しに空のセル・重複があれば ``ExcelError``
    - 全部空の行は除く
    - 値はセルのまま（数値は数値、日付は ``datetime``）。空のセルは ``""``。
      ``types`` にある列だけ変換関数を通す

    Args:
        rows: 見出し行を含む行のリスト。
        types: 列名 → 変換関数（``Excel(types=...)``）。
        label: エラーメッセージに出す名前（シート名など）。
    """
    if not rows:
        raise ExcelError(_empty_excel_table_message(label, "テーブル範囲を読み取れませんでした"))
    # ref が定義する列数をそのまま使う。末尾の空見出しを切り捨てると、
    # テーブル定義の壊れを見逃し、後ろの列データを失うため。
    headers = list(rows[0])
    empty_columns = [index for index, header in enumerate(headers, 1) if header is None]
    if empty_columns:
        raise ExcelError(_empty_header_message(empty_columns))
    duplicate_headers = [header for header in dict.fromkeys(headers) if headers.count(header) > 1]
    if duplicate_headers:
        raise ExcelError(_duplicate_header_message(duplicate_headers))
    result = [
        {
            str(header): ("" if value is None else value)
            for header, value in zip(headers, row, strict=True)
        }
        for row in rows[1:]
        if any(value is not None for value in row)
    ]
    return Table([str(header) for header in headers], result, types=types)


class ExcelTable:
    """Excel のテーブルを1つの表として操作する。

    Sheet の表示操作と分けることで、表データの読み書きがレイアウト変更へ
    意図せず影響されないようにしている。読み取りはどのシートの表でもできるが、
    書き込みは Python 管理の表（``PY_`` シートの ``PY_T_`` テーブル）だけ。
    """

    def __init__(self, excel: Excel, worksheet: Worksheet, name: str | None = None) -> None:
        self._excel = excel
        self._worksheet = worksheet
        self._name = name

    def read(self, *, force_com: bool = False) -> Table:
        """Excelテーブルの実際の定義範囲だけを読み、値を返す。

        シートの使用範囲ではなく Excel が保持する ``ref`` を使うため、表の外に
        ある無関係なセルを現在の Table に混ぜません。数式の計算結果が
        保存されていない場合だけ内部でCOMへ切り替えます。``force_com=True``
        はキャッシュを信頼できないブックをExcel実機で強制再計算します。
        """
        self._excel._ensure_open()
        if self._name is None:
            table_names = list(self._worksheet.tables)
            if len(table_names) != 1:
                raise table_not_unique_error(self._worksheet.title, table_names)
            self._name = table_names[0]
        excel_table = self._worksheet.tables[self._name]
        min_col, min_row, max_col, max_row = _table_boundaries(excel_table.ref)
        logger.debug(
            "ExcelTable.read: sheet=%s table=%s ref=%s force_com=%s",
            self._worksheet.title,
            self._name,
            excel_table.ref,
            force_com,
        )
        formula_cells = [
            cell
            for row in self._worksheet.iter_rows(
                min_row=min_row + 1, max_row=max_row, min_col=min_col, max_col=max_col
            )
            for cell in row
            if isinstance(cell.value, str) and cell.value.startswith("=")
        ]
        if force_com or (formula_cells and self._excel._is_dirty):
            rows = self._excel._read_range_with_com(
                self._worksheet.title, min_col, min_row, max_col, max_row
            )
        elif formula_cells:
            rows, needs_com = self._excel._computed._cached_range(
                self._worksheet.title, min_col, min_row, max_col, max_row
            )
            if needs_com:
                rows = self._excel._read_range_with_com(
                    self._worksheet.title, min_col, min_row, max_col, max_row
                )
        else:
            # 数式がない表は現在のメモリ上の値を読む。新規ブックはまだ
            # 作業ファイルが無いため、毎回キャッシュ用ブックを開いてはいけない。
            rows = [
                tuple(cell.value for cell in row)
                for row in self._worksheet.iter_rows(
                    min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col
                )
            ]
        table = table_from_rows(rows, self._excel._types, self._worksheet.title)
        logger.debug(
            "ExcelTable.read: 読み込み完了: sheet=%s table=%s columns=%d rows=%d",
            self._worksheet.title,
            self._name,
            len(table.columns),
            len(table),
        )
        return table

    def replace(
        self,
        rows: list[dict[str, Value]] | Table,
        *,
        allow_formula_overwrite: bool = False,
    ) -> None:
        """テーブルの中身全体を置き換える。

        既存データ部に人が入れた数式があると、既定では ``ExcelError``
        で止める。数式を値で潰すと依存セルや集計式が壊れたことに遅れて気づくため。
        意図的に上書きしてよいときだけ ``allow_formula_overwrite=True`` を渡す。

        渡された ``Table`` が **既存の数式列を含まない** 場合、その列はそのまま
        保持される。行が増えたぶんは、既存の数式を
        ``openpyxl.formula.translate.Translator`` で下方向へずらして埋める。
        行が減ったぶんは、数式セルの値を消す。

        見出しの列は **既存の見出しと名前で対応付ける**。既存の見出しに無い
        列名が含まれていた場合は ``ExcelError``。

        書き込み先は Python 管理のシート・テーブルに限る。シートが ``PY_``、
        テーブルが ``PY_T_`` で始まらなければ ``ExcelError``（他の仕組みが
        作った表へ Python が書き込まないため）。読むだけなら接頭辞はなくてよい。
        """
        self._excel._ensure_writable("replace")
        if self._name is None:
            names = list(self._worksheet.tables)
            if len(names) != 1:
                raise table_not_unique_error(self._worksheet.title, names)
            self._name = names[0]
        # 他の仕組み（ODBC・人・VBA）が作った表へ Python が書き込まないよう、
        # 書き込み前に接頭辞を確かめる。読むだけなら接頭辞はなくてよい。
        self._excel._ensure_python_table_target(self._worksheet.title, self._name)
        excel_table = self._worksheet.tables[self._name]
        min_col, min_row, max_col, max_row = _table_boundaries(excel_table.ref)

        existing_headers = [
            str(self._worksheet.cell(row=min_row, column=col).value or "")
            for col in range(min_col, max_col + 1)
        ]
        formula_columns = self._detect_formula_columns(
            min_col=min_col,
            min_row=min_row,
            max_col=max_col,
            max_row=max_row,
            headers=existing_headers,
        )

        table = rows if isinstance(rows, Table) else Table(list(rows[0]) if rows else [], rows)
        rows_list = table.to_rows()
        passed_columns = [str(c) for c in table.columns]

        logger.debug(
            "ExcelTable.replace: sheet=%s table=%s columns=%d rows=%d allow_formula_overwrite=%s",
            self._worksheet.title,
            self._name,
            len(passed_columns),
            len(rows_list),
            allow_formula_overwrite,
        )

        self._validate_replace_columns(
            passed_columns=passed_columns,
            existing_headers=existing_headers,
            formula_columns=formula_columns,
            allow_formula_overwrite=allow_formula_overwrite,
            min_col=min_col,
            min_row=min_row,
            max_col=max_col,
            max_row=max_row,
        )

        existing_col_by_name = {name: idx for idx, name in enumerate(existing_headers, min_col)}

        # 見出し行は渡された列を既存位置に書き込む（位置ではなく名前で対応付ける）
        for col_name in passed_columns:
            col_num = existing_col_by_name[col_name]
            self._worksheet.cell(row=min_row, column=col_num, value=col_name)

        # 行データの書き込み（数式列には触らない）
        for row_number, row in enumerate(rows_list, min_row + 1):
            for col_name in passed_columns:
                col_num = existing_col_by_name[col_name]
                self._worksheet.cell(row=row_number, column=col_num, value=row.get(col_name, ""))
        if not rows_list:
            # Excel のテーブルは見出しの下に 1 行を残す（下の new_max_row）。その行の値を
            # 消さないと、0 件の日にも前回の 1 行目が読めてしまう。数式列の式は、次に行が
            # 増えたときの元になるので残す
            for col_name in passed_columns:
                col_num = existing_col_by_name[col_name]
                self._worksheet.cell(row=min_row + 1, column=col_num).value = None

        # 数式列の埋め込み・クリア
        self._fill_formula_columns(
            min_col=min_col,
            min_row=min_row,
            old_max_row=max_row,
            new_row_count=len(rows_list),
            headers=existing_headers,
            formula_columns=formula_columns,
        )

        # 行が減った場合：旧データ行の全セルをクリア
        new_max_row = min_row + max(len(rows_list), 1)
        self._clear_removed_cells(
            min_col=min_col,
            old_max_col=max_col,
            old_max_row=max_row,
            new_max_row=new_max_row,
        )

        # ref を更新（列幅は変えない）
        last_cell = self._worksheet.cell(new_max_row, max_col).coordinate
        excel_table.ref = f"{self._worksheet.cell(min_row, min_col).coordinate}:{last_cell}"
        self._excel._mark_dirty()
        logger.debug(
            "ExcelTable.replace: 書き込み完了: sheet=%s table=%s new_ref=%s",
            self._worksheet.title,
            self._name,
            excel_table.ref,
        )

    def append(
        self,
        rows: list[dict[str, Value]] | dict[str, Value] | Table,
        *,
        allow_formula_overwrite: bool = False,
    ) -> None:
        """Table、1行、または行リストを既存テーブルの末尾へ追加する。

        既存テーブルに数式列があっても、その列は保持される。渡された行に
        数式列が含まれている場合は ``ExcelError``
        （``allow_formula_overwrite=True`` で上書き可能）。

        書き込み先は Python 管理のシート・テーブルに限る（``replace`` と同じ）。
        """
        self._excel._ensure_writable("append")
        if self._name is None:
            names = list(self._worksheet.tables)
            if len(names) != 1:
                raise table_not_unique_error(self._worksheet.title, names)
            self._name = names[0]
        # ``replace`` と同じ安全装置。接頭辞が無い表へ追記しない。
        self._excel._ensure_python_table_target(self._worksheet.title, self._name)
        excel_table = self._worksheet.tables[self._name]
        min_col, min_row, max_col, max_row = _table_boundaries(excel_table.ref)

        existing_headers = [
            str(self._worksheet.cell(row=min_row, column=col).value or "")
            for col in range(min_col, max_col + 1)
        ]
        formula_columns = self._detect_formula_columns(
            min_col=min_col,
            min_row=min_row,
            max_col=max_col,
            max_row=max_row,
            headers=existing_headers,
        )

        if isinstance(rows, Table):
            additions = rows.to_rows()
            additions_columns = [str(c) for c in rows.columns]
        elif isinstance(rows, dict):
            additions = [rows]
            additions_columns = list(rows.keys())
        elif isinstance(rows, list):
            additions = rows
            additions_columns = list(rows[0].keys()) if rows else []
        else:
            raise InvalidTableInputError(
                "ExcelTable の追記には Table、1行、または行リストを指定してください。"
            )

        logger.debug(
            "ExcelTable.append: sheet=%s table=%s additions=%d columns=%d "
            "allow_formula_overwrite=%s",
            self._worksheet.title,
            self._name,
            len(additions),
            len(additions_columns),
            allow_formula_overwrite,
        )

        # 表に無い列を黙って捨てると、綴りを間違えた列の値が消える（replace と同じく止める）
        unknown = list(
            dict.fromkeys(c for row in additions for c in row if c not in existing_headers)
        )
        if unknown:
            raise _table_column_mismatch_error(self._name, unknown)

        formula_in_additions = [c for c in additions_columns if c in formula_columns]

        # 数式列を追加しようとしていたらエラー
        if formula_in_additions and not allow_formula_overwrite:
            formula_locations = [
                cell.coordinate
                for row in self._worksheet.iter_rows(
                    min_row=min_row + 1,
                    max_row=max_row,
                    min_col=min_col,
                    max_col=max_col,
                )
                for cell in row
                if isinstance(cell.value, str) and cell.value.startswith("=")
            ]
            raise _table_formula_overwrite_error(self._name, formula_locations)

        # 数式列を含めて既存行を読む（COM 経由の read() を避け、ワークシートから直接読む）
        current_rows = self._read_worksheet_rows(
            min_col=min_col,
            min_row=min_row,
            max_col=max_col,
            max_row=max_row,
            headers=existing_headers,
        )

        if formula_in_additions:
            # 数式列の値を上書きする: current に additions を結合し、replace に渡す
            current = Table(existing_headers, current_rows)
            current.append(additions)
            self.replace(current, allow_formula_overwrite=True)
            return

        # 数式列は保持する: current と additions から数式列を除外して replace に渡す
        non_formula_columns = [c for c in existing_headers if c not in formula_columns]
        if not non_formula_columns:
            # すべての既存列が数式列。書き込める列が無いので何もしない。
            logger.debug(
                "ExcelTable.append: 全列が数式列のため追記できる列がありません: sheet=%s table=%s",
                self._worksheet.title,
                self._name,
            )
            return
        filtered_current_rows = [
            {header: row[header] for header in non_formula_columns} for row in current_rows
        ]
        filtered_additions = [
            {c: row[c] for c in non_formula_columns if c in row} for row in additions
        ]
        filtered_table = Table(non_formula_columns, filtered_current_rows)
        filtered_table.append(filtered_additions)
        self.replace(filtered_table)

    def count(self) -> int:
        """データ行数を返す。"""
        count = len(self.read())
        logger.debug(
            "ExcelTable.count: sheet=%s table=%s rows=%d",
            self._worksheet.title,
            self._name,
            count,
        )
        return count

    def _validate_replace_columns(
        self,
        *,
        passed_columns: list[str],
        existing_headers: list[str],
        formula_columns: set[str],
        allow_formula_overwrite: bool,
        min_col: int,
        min_row: int,
        max_col: int,
        max_row: int,
    ) -> None:
        """``replace`` が書き込む前に、列の対応と数式列の扱いを確かめる。

        書き込みを始めてから列違いに気づくと、途中まで書けたブックが残る。
        ``replace`` 本体から切り出しているのは、書き込みの流れと検査の流れを
        混ぜないためで、判定内容はここに集約する。

        Raises:
            TableError: 列を1つも持たない ``Table`` を渡した場合。
            ExcelError: 既存の見出しに無い列名が含まれる、または
                数式列でない既存列が渡された ``Table`` から欠けている場合、
                ``allow_formula_overwrite`` が偽のまま数式列を上書きしようとした場合。
        """
        # このメソッドは `replace()` から呼ばれる前提で、`replace()` は冒頭の
        # `if self._name is None` ブロックで必ず値を確定させてから呼ぶ。
        assert self._name is not None
        if not any(passed_columns):
            raise _empty_columns_error()

        # 既存の見出しに無い列名はエラー（黙って無視しない）
        missing_in_existing = [c for c in passed_columns if c not in existing_headers]
        if missing_in_existing:
            raise _table_column_mismatch_error(self._name, missing_in_existing)

        # 既存テーブルから省かれた列は、すべて数式列である必要がある
        omitted = [c for c in existing_headers if c not in passed_columns]
        non_formula_omitted = [c for c in omitted if c not in formula_columns]
        if non_formula_omitted:
            raise _table_column_mismatch_error(self._name, non_formula_omitted)

        # 渡された Table に数式列が含まれているならエラー
        if allow_formula_overwrite:
            return
        if not any(c in formula_columns for c in passed_columns):
            return
        formula_locations = [
            cell.coordinate
            for row in self._worksheet.iter_rows(
                min_row=min_row + 1,
                max_row=max_row,
                min_col=min_col,
                max_col=max_col,
            )
            for cell in row
            if isinstance(cell.value, str) and cell.value.startswith("=")
        ]
        raise _table_formula_overwrite_error(self._name, formula_locations)

    def _detect_formula_columns(
        self,
        *,
        min_col: int,
        min_row: int,
        max_col: int,
        max_row: int,
        headers: list[str],
    ) -> set[str]:
        """既存データ部の数式セルを持つ列（見出し名）の集合を返す。

        見出し行は通常文字列なので対象外。
        """
        formula_columns: set[str] = set()
        for row in self._worksheet.iter_rows(
            min_row=min_row + 1, max_row=max_row, min_col=min_col, max_col=max_col
        ):
            for cell, header in zip(row, headers, strict=True):
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    formula_columns.add(header)
        return formula_columns

    def _read_worksheet_rows(
        self,
        *,
        min_col: int,
        min_row: int,
        max_col: int,
        max_row: int,
        headers: list[str],
    ) -> list[dict[str, object]]:
        """ワークシートから既存テーブルの行を読む（COM を使わない）。

        ``read()`` は数式の計算結果を再計算するために Excel 実機 (COM) を呼ぶ
        ことがある。``append()`` で数式列を保持したい場合は数式セルを読み捨てる
        ので、ここでは COM を経由せずワークシートの生の値をそのまま使う。
        """
        result: list[dict[str, object]] = []
        for row in self._worksheet.iter_rows(
            min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col
        ):
            values = [cell.value for cell in row]
            if all(value is None for value in values):
                continue
            result.append(
                {
                    str(header): ("" if value is None else value)
                    for header, value in zip(headers, values, strict=True)
                }
            )
        # 先頭行はヘッダーなので除く
        return result[1:] if result else []

    def _fill_formula_columns(
        self,
        *,
        min_col: int,
        min_row: int,
        old_max_row: int,
        new_row_count: int,
        headers: list[str],
        formula_columns: set[str],
    ) -> None:
        """数式列のセルを Translator で下方向へコピー、または余った行をクリアする。

        行が増えた場合は既存最終データ行の数式を起点に下方向へ翻訳、
        行が減った場合は余った行の式セルをクリアする。
        数式列が無いテーブルでは何もしない。
        """
        if not formula_columns:
            return
        new_max_row = min_row + max(new_row_count, 1)
        for col_index, header in enumerate(headers):
            col_num = min_col + col_index
            if header not in formula_columns:
                continue
            # 既存のデータ行のうち、直近の数式セルをコピー元にする
            source_cell = None
            for r in range(old_max_row, min_row, -1):
                cell = self._worksheet.cell(row=r, column=col_num)
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    source_cell = cell
                    break
            if source_cell is None:
                # 既存データ行に数式が無い → 翻訳元が無いので何もしない
                continue
            if new_max_row > old_max_row:
                # 行が増えた: Translator で下方向へコピー
                translator = Translator(source_cell.value, origin=source_cell.coordinate)
                for new_row in range(old_max_row + 1, new_max_row + 1):
                    target_ref = self._worksheet.cell(row=new_row, column=col_num).coordinate
                    self._worksheet.cell(
                        row=new_row,
                        column=col_num,
                        value=translator.translate_formula(target_ref),
                    )

    def _clear_removed_cells(
        self,
        *,
        min_col: int,
        old_max_col: int,
        old_max_row: int,
        new_max_row: int,
    ) -> None:
        """行が減った場合のみ、置換後の実テーブル範囲から外れる旧セルの値を空にする。

        列幅は変えないため、列方向のクリアは行わない。
        """
        if new_max_row >= old_max_row:
            return
        for row_number in range(new_max_row + 1, old_max_row + 1):
            for column in range(min_col, old_max_col + 1):
                self._worksheet.cell(row=row_number, column=column).value = None


def _table_boundaries(excel_table_ref: str) -> tuple[int, int, int, int]:
    """Excel テーブル ref を int 4 要素 ``(min_col, min_row, max_col, max_row)`` へ正規化する。

    openpyxl の ``range_boundaries()`` は返り値を ``tuple[int | None, ...]`` と推論するが、
    Excel テーブル ref は validated 済みの範囲なので通常 ``None`` にはならない。
    呼び出し側で None を意識せずに済むよう、ここで ``int`` へ揃えて返す。

    もし ``None`` が現れた場合のフォールバックは 0 とする。空テーブルを置換した結果として
    ref の各値が 0 に丸まっても、その直後の ``cell(...)`` 呼び出しが「先頭セル」として
    動くので、利用者に見える不整合は出ない（発注元の判断）。
    """
    min_col, min_row, max_col, max_row = range_boundaries(excel_table_ref)
    return (
        0 if min_col is None else min_col,
        0 if min_row is None else min_row,
        0 if max_col is None else max_col,
        0 if max_row is None else max_row,
    )
