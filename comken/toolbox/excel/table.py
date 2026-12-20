"""comken/toolbox/excel/table.py — Excel のテーブルを操作する。"""

# Excel を TYPE_CHECKING 内だけで import して注釈に使うため、注釈の評価を遅延する。
from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, cast

from openpyxl.formula.translate import Translator
from openpyxl.utils.cell import range_boundaries
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import Table as OpenPyXLTable
from openpyxl.worksheet.table import TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from comken.core.table.model import Table
from comken.core.types import TypeMap, Value
from comken.exceptions import ExcelError, InvalidTableInputError, TableError
from comken.toolbox.excel.computed import is_formula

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
        f"見出し行に空のセルがあります。列番号: {columns}"
        "\n対処: Excel の見出し行の空欄を直す。"
        "テーブル定義範囲が狭すぎないか、別のシートの表と取り違えていないか確認してください。"
    )


def _duplicate_header_message(headers: object) -> str:
    """``ExcelError`` の「見出しの重複」文言。"""
    return (
        f"見出し行に同じ見出しがあります: {headers}"
        "\n対処: Excel の見出しを重複しない名前に変える。"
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


def _unknown_columns_error(table_name: str, columns: list[str]) -> ExcelError:
    """``ExcelError`` の「表の見出しに無い列を渡した」文言。"""
    return ExcelError(
        f"Excel テーブル「{table_name}」の見出しに無い列があります: {', '.join(columns)}"
        "\n対処: 渡す Table の列名を、表の見出しに合わせてください。"
    )


def _missing_columns_error(table_name: str, columns: list[str]) -> ExcelError:
    """``ExcelError`` の「表の見出しにある列が足りない」文言。"""
    return ExcelError(
        f"渡した Table に、Excel テーブル「{table_name}」の列が足りません: {', '.join(columns)}"
        "\n対処: 足りない列を Table に足してください。"
        "省けるのは、数式が入っている列だけです（数式はそのまま残ります）。"
    )


def _ensure_no_overlap(worksheet: Worksheet, name: str, ref: str) -> None:
    """表 ``name`` を範囲 ``ref`` に書いても、同じシートの別の表に重ならないか確かめる。

    重なったまま書くと、別の表の中身が消え、Excel で開くときに修復を求められる。
    """
    min_col, min_row, max_col, max_row = _table_boundaries(ref)
    for other in worksheet.tables.values():
        left, top, right, bottom = _table_boundaries(other.ref)
        is_apart = max_col < left or right < min_col or max_row < top or bottom < min_row
        if other.displayName != name and not is_apart:
            raise ExcelError(
                f"テーブル「{name}」の範囲（{ref}）が、同じシート「{worksheet.title}」の"
                f"テーブル「{other.displayName}」（{other.ref}）に重なります。書き込みませんでした。"
                "\n対処: 表ごとにシートを分けてください。1 枚に並べるときは、"
                f'create_table("{name}", table, "H1") のように重ならない位置を指定し、'
                "行が増える表の下は空けてください。"
            )


def add_table_definition(worksheet: Worksheet, name: str, ref: str) -> None:
    """範囲 ``ref`` をテーブル ``name`` にする（値は書かない）。"""
    _ensure_no_overlap(worksheet, name, ref)
    excel_table = OpenPyXLTable(displayName=name, ref=ref)
    excel_table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium2",
        showFirstColumn=False,
        showLastColumn=False,
        showRowStripes=True,
        showColumnStripes=False,
    )
    worksheet.add_table(excel_table)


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
        """Excel ブックとワークシートと、対象のテーブル名を紐づけた状態を作る。

        ``name`` を省くと、シートに 1 つだけあるテーブルに決まる（``_resolve_name``）。
        """
        self._excel = excel
        self._worksheet = worksheet
        self._name = name

    def _resolve_name(self) -> str:
        """テーブル名を返す。省略されていれば、シートにある 1 つだけのテーブルに決める。"""
        if self._name is None:
            names = list(self._worksheet.tables)
            if len(names) != 1:
                raise table_not_unique_error(self._worksheet.title, names)
            self._name = names[0]
        return self._name

    def read(self, *, force_com: bool = False) -> Table:
        """Excelテーブルの実際の定義範囲だけを読み、値を返す。

        シートの使用範囲ではなく Excel が保持する ``ref`` を使うため、表の外に
        ある無関係なセルを現在の Table に混ぜません。数式の計算結果が
        保存されていない場合だけ内部でCOMへ切り替えます。``force_com=True``
        はキャッシュを信頼できないブックをExcel実機で強制再計算します。
        """
        self._excel._ensure_open()
        name = self._resolve_name()
        excel_table = self._worksheet.tables[name]
        min_col, min_row, max_col, max_row = _table_boundaries(excel_table.ref)
        logger.debug(
            "ExcelTable.read: sheet=%s table=%s ref=%s force_com=%s",
            self._worksheet.title,
            self._name,
            excel_table.ref,
            force_com,
        )
        has_formula = any(
            is_formula(cell.value)
            for row in self._worksheet.iter_rows(
                min_row=min_row + 1, max_row=max_row, min_col=min_col, max_col=max_col
            )
            for cell in row
        )
        # 値の取り方を 3 通りに分ける。強制再計算・数式の再計算・メモリ上の値を
        # そのまま読む、の 3 つ。数式が無い表は COM を開かずに済む。
        if force_com or (has_formula and self._excel._is_dirty):
            rows = self._excel._read_range_with_com(
                self._worksheet.title, min_col, min_row, max_col, max_row
            )
        elif has_formula:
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
        name = self._resolve_name()
        # 他の仕組み（ODBC・人・VBA）が作った表へ Python が書き込まないよう、
        # 書き込み前に接頭辞を確かめる。読むだけなら接頭辞はなくてよい。
        self._excel._ensure_python_table_target(self._worksheet.title, name)
        excel_table = self._worksheet.tables[name]
        min_col, min_row, max_col, max_row = _table_boundaries(excel_table.ref)

        existing_headers = [
            str(self._worksheet.cell(row=min_row, column=col).value or "")
            for col in range(min_col, max_col + 1)
        ]
        # 既存にどの列があり、どれが数式列かを先に調べる。書ける範囲は
        # この 2 つから決まるので、調べてから決める。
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

        # 渡す Table の列と既存の見出しを突き合わせる。既存に無い列・足りない列・
        # 数式を値で潰そうとしている場合は、ここで止まってから書き込む。
        if not any(passed_columns):
            raise _empty_columns_error()
        unknown = [c for c in passed_columns if c not in existing_headers]
        if unknown:
            raise _unknown_columns_error(name, unknown)
        # 省けるのは数式列だけ
        missing = [
            c for c in existing_headers if c not in passed_columns and c not in formula_columns
        ]
        if missing:
            raise _missing_columns_error(name, missing)
        if not allow_formula_overwrite:
            self._ensure_no_formula_overwrite(name, passed_columns, formula_columns)
        # Excel のテーブルは、0 件でも見出しの下に 1 行を残す
        new_max_row = min_row + max(len(rows_list), 1)
        first_cell = self._worksheet.cell(min_row, min_col).coordinate
        new_ref = f"{first_cell}:{self._worksheet.cell(new_max_row, max_col).coordinate}"
        _ensure_no_overlap(self._worksheet, name, new_ref)

        # 見出し名と列番号の対応。既存の見出しの並び順を基準にするので、
        # 新しい Table の列の並び順が違っても、同じ列に書かれる。
        column_numbers = {header: col for col, header in enumerate(existing_headers, min_col)}
        # 見出しは文字列でないと、Excel で開くときに壊れたファイルとみなされる
        for column in passed_columns:
            self._worksheet.cell(min_row, column_numbers[column], column)
        # 行データの書き込み（数式列には触らない）。0 件でも残る 1 行は、値を消さないと
        # 前回の 1 行目が読めてしまう。数式は、次に行が増えたときの元になるので残す
        for row_number, row in enumerate(rows_list or [{}], min_row + 1):
            for column in passed_columns:
                cell = self._worksheet.cell(row=row_number, column=column_numbers[column])
                cell.value = row.get(column)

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
        self._clear_removed_cells(
            min_col=min_col,
            old_max_col=max_col,
            old_max_row=max_row,
            new_max_row=new_max_row,
        )

        # ref を更新（列幅は変えない）。絞り込みの範囲も合わせないと、Excel で絞り込んだとき
        # 増えた行が対象から外れる
        excel_table.ref = new_ref
        if excel_table.autoFilter is not None:
            excel_table.autoFilter.ref = new_ref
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
        name = self._resolve_name()
        # ``replace`` と同じ安全装置。接頭辞が無い表へ追記しない。
        self._excel._ensure_python_table_target(self._worksheet.title, name)
        excel_table = self._worksheet.tables[name]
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
        elif isinstance(rows, dict):
            additions = [rows]
        elif isinstance(rows, list):
            additions = rows
        else:
            raise InvalidTableInputError(
                "ExcelTable の追記には Table、1行、または行リストを指定してください。"
            )
        logger.debug(
            "ExcelTable.append: sheet=%s table=%s additions=%d allow_formula_overwrite=%s",
            self._worksheet.title,
            name,
            len(additions),
            allow_formula_overwrite,
        )
        if not additions:
            return

        # 足す行にどの列が含まれるかを見る。数式を値で潰す指定が無ければ、
        # 数式列を含む行はここで止まる。
        added_columns = list(dict.fromkeys(column for row in additions for column in row))
        if not allow_formula_overwrite:
            self._ensure_no_formula_overwrite(name, added_columns, formula_columns)
        # 数式列は渡さずに replace へ任せる（既存の数式が残り、増えた行にも入る）。
        # 数式を値で上書きするときだけ、数式列も渡す
        overwrites_formula = any(column in formula_columns for column in added_columns)
        columns = [c for c in existing_headers if overwrites_formula or c not in formula_columns]
        # 既存の表を読み直して、追記後の表を 1 枚にまとめる。
        # replace は表全体の行を要求するため、既存の行を読み直すことになる。
        current = Table(
            columns,
            self._read_worksheet_rows(
                min_col=min_col,
                min_row=min_row,
                max_col=max_col,
                max_row=max_row,
                headers=existing_headers,
                columns=columns,
            ),
        )
        # 表に無い列・足りない列は、ここで Table が止める
        current.append(additions)
        self.replace(current, allow_formula_overwrite=overwrites_formula)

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

    def _ensure_no_formula_overwrite(
        self, name: str, columns: list[str], formula_columns: dict[str, str]
    ) -> None:
        """書き込む列に数式の列があれば止める。"""
        locations = [formula_columns[column] for column in columns if column in formula_columns]
        if locations:
            raise _table_formula_overwrite_error(name, locations)

    def _detect_formula_columns(
        self,
        *,
        min_col: int,
        min_row: int,
        max_col: int,
        max_row: int,
        headers: list[str],
    ) -> dict[str, str]:
        """数式がある列の ``{見出し: 最初の数式セルの位置}`` を返す（見出し行は見ない）。"""
        # 同じ列に数式が複数あっても 1 か所だけ覚える（エラー文で 1 列につき
        # 1 か所だけ示すため）。``setdefault`` なので最初に見つかったセルが残る。
        formula_columns: dict[str, str] = {}
        for row in self._worksheet.iter_rows(
            min_row=min_row + 1, max_row=max_row, min_col=min_col, max_col=max_col
        ):
            for cell, header in zip(row, headers, strict=True):
                if is_formula(cell.value):
                    formula_columns.setdefault(header, cell.coordinate)
        return formula_columns

    def _read_worksheet_rows(
        self,
        *,
        min_col: int,
        min_row: int,
        max_col: int,
        max_row: int,
        headers: list[str],
        columns: list[str],
    ) -> list[dict[str, object]]:
        """ワークシートから既存テーブルの ``columns`` の列を読む（COM を使わない）。

        ``read()`` は数式の計算結果を再計算するために Excel 実機 (COM) を呼ぶ
        ことがある。``append()`` で数式列を保持したい場合は数式セルを読み捨てる
        ので、ここでは COM を経由せずワークシートの生の値をそのまま使う。

        ``columns`` が全部空の行は除く。0 件のとき見出しの下に残した 1 行（数式だけが
        入っている）を、データの 1 行と数えないため。
        """
        result: list[dict[str, object]] = []
        # 既存の行を dict にして集める。``columns`` のどれかに値がある行だけ
        # 残す（全部空の行は見出しの下に残した 1 行なので数えない）。
        for row in self._worksheet.iter_rows(
            min_row=min_row + 1,
            max_row=max_row,
            min_col=min_col,
            max_col=max_col,
            values_only=True,
        ):
            values = dict(zip(headers, row, strict=True))
            if any(values[column] is not None for column in columns):
                result.append({column: values[column] for column in columns})
        return result

    def _fill_formula_columns(
        self,
        *,
        min_col: int,
        min_row: int,
        old_max_row: int,
        new_row_count: int,
        headers: list[str],
        formula_columns: dict[str, str],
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
                if is_formula(cell.value):
                    source_cell = cell
                    break
            if source_cell is None:
                # 既存データ行に数式が無い → 翻訳元が無いので何もしない
                continue
            if new_max_row > old_max_row:
                # 行が増えた: Translator で下方向へコピー
                source = source_cell.value
                is_array = isinstance(source, ArrayFormula)
                translator = Translator(
                    source.text if is_array else source, origin=source_cell.coordinate
                )
                for new_row in range(old_max_row + 1, new_max_row + 1):
                    target_ref = self._worksheet.cell(row=new_row, column=col_num).coordinate
                    formula = translator.translate_formula(target_ref)
                    self._worksheet.cell(
                        row=new_row,
                        column=col_num,
                        value=ArrayFormula(target_ref, formula) if is_array else formula,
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
    """Excel テーブルの ref を ``(min_col, min_row, max_col, max_row)`` にする。

    ``range_boundaries()`` の型には ``None``（``"A:A"`` のような列全体）も入るが、
    テーブルの ref は必ず行と列を持つ。
    """
    return cast("tuple[int, int, int, int]", range_boundaries(excel_table_ref))
