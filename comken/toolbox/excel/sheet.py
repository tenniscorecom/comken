"""comken/toolbox/excel/sheet.py — Excel シートを操作する。"""

# Excel を TYPE_CHECKING 内だけで import して注釈に使うため、注釈の評価を遅延する。
from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from copy import copy
from typing import TYPE_CHECKING, Any

from openpyxl import Workbook
from openpyxl.styles import PatternFill
from openpyxl.utils.cell import coordinate_from_string, range_boundaries
from openpyxl.worksheet.table import Table as OpenPyXLTable
from openpyxl.worksheet.table import TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from comken.core.columns import col_to_num, num_to_col
from comken.core.table.model import Table
from comken.core.types import Row
from comken.exceptions import (
    ExcelError,
    InvalidColumnError,
    InvalidTableInputError,
    TableError,
)
from comken.toolbox.excel.computed import ComputedValueReader
from comken.toolbox.excel.table import ExcelTable

if TYPE_CHECKING:
    from comken.toolbox.excel.workbook import Excel

# Excel テーブル名でセル参照と紛らわしい形（A1, R1C1 など）に該当するパターン。
# 数字始まりは別条件ではじくので、ここでは数字を含まない / 含み得る両方を許容する。
_CELL_REFERENCE_PATTERN = re.compile(r"^[A-Z]+[0-9]+$|^R[0-9]+C[0-9]+$", re.IGNORECASE)
# Excel がテーブル名に許さない特殊文字。バッククォート・鉤括弧・パス区切りなどを含む。
_FORBIDDEN_TABLE_CHARACTERS = frozenset("[]/\\:*?\"<>|'`#%@$&+={}~")

logger = logging.getLogger(__name__)


def _data_sheet_access_error(sheet_name: str, operation: str) -> ExcelError:
    """データシートと表示用シートの責務違反のメッセージを組み立てる。"""
    return ExcelError(
        f"シート「{sheet_name}」では {operation} を使用できません。\n"
        "データシートは table()、表示用シートはセル・範囲 API で操作してください。"
    )


def _invalid_table_name_error(name: str) -> ExcelError:
    """テーブル命名規則違反のメッセージを組み立てる。"""
    return ExcelError(
        f"テーブル名「{name}」は Excel で使用できません。\n"
        "空白を含めず、数字以外から始まり、セル参照（A1、R1C1 など）と"
        "紛らわしくない名前を指定してください。"
    )


class Sheet:
    """Excel シートのデータ領域または表示領域を操作する。"""

    PY_TABLE_PREFIX = "PY_T_"

    def __init__(self, excel: Excel, worksheet: Worksheet) -> None:
        self._excel = excel
        self._worksheet = worksheet

    @property
    def is_data_sheet(self) -> bool:
        """``PY_`` 接頭辞付きのデータシートか返す。"""
        return self._excel._is_data_sheet_name(self._worksheet.title)

    def table(self, name: str | None = None) -> ExcelTable:
        """シートの Excel テーブルを返す。読み取り用の入口。

        どのシートでも呼べる。接頭辞は補わず、渡された名前をそのまま探す。
        ODBC や人が作った接頭辞無しの表も ``table("クエリ1")`` で読み取れる。
        """
        table_names = list(self._worksheet.tables)
        if name is not None and name not in table_names:
            raise ExcelError(
                f"テーブルが見つかりません: {name}  存在するテーブル: {table_names}\n"
                "対処: エラーに表示された既存テーブル名を確認してください。"
            )
        if name is None and len(table_names) > 1:
            raise TableError(
                "1シートに複数テーブルがあります。table(name)で指定してください。"
                "\n対処: 対象が読み取り専用でないか、指定したテーブル名が正しいか確認してください。"
            )
        logger.debug(
            "Sheet.table を取得しました: sheet=%s name=%s",
            self._worksheet.title,
            name,
        )
        return ExcelTable(self._excel, self._worksheet, name)

    def _find_table(self, name: str) -> ExcelTable | None:
        """同名のテーブルがあれば返す。無ければ ``None`` を返す。

        ``table()`` は「無ければ例外」なので、「有るかどうか」で分岐したい
        場面ではこちらを使う（``Excel.write`` が使う）。接頭辞は補わない。
        """
        if name not in self._worksheet.tables:
            return None
        return ExcelTable(self._excel, self._worksheet, name)

    def create_table(self, name: str, table: Table, start_cell: str = "A1") -> ExcelTable:
        """Python管理用の実テーブルを新規作成する。

        ``name`` は ``PY_T_`` で始まる名前だけを受け付ける。接頭辞は comken が
        補わないので、呼び出し側が接頭辞込みで書く。

        ``start_cell`` は見出しの左上セルです。作成直後の Table はメモリ上の
        現在値で、Excel ファイルへの保存は Excel の save/with 契約で後から行います。
        """
        if not self.is_data_sheet:
            raise _data_sheet_access_error(self._worksheet.title, "create_table")
        self._ensure_python_table_name(
            name, f'create_table("{Sheet.PY_TABLE_PREFIX}{name}", table)'
        )
        self._validate_table_name(name)
        workbook = self._excel._workbook
        assert workbook is not None  # Sheet は _ensure_normal_workbook() の後にしか作られない
        if any(name in worksheet.tables for worksheet in workbook.worksheets):
            raise ExcelError(
                f"テーブル「{name}」は既に存在します。\n"
                "別のテーブル名を指定してください。\n"
                f"無ければ作り、あれば置き換える場合は "
                f'write("{self._worksheet.title}", "{name}", table) を使ってください。\n'
                f"既存のテーブルを置き換える場合は "
                f'table("{name}").replace(table) を使ってください。'
            )
        if not isinstance(table, Table):
            raise InvalidTableInputError("create_table には Table を指定してください。")
        if not table.columns:
            raise InvalidTableInputError("列がないTableはExcelテーブルにできません。")
        try:
            start_column, start_row = coordinate_from_string(start_cell)
            start_column_number = col_to_num(start_column)
        except (TypeError, ValueError, InvalidColumnError):
            raise InvalidTableInputError(f"start_cell が不正です: {start_cell!r}") from None
        logger.debug(
            "create_table を開始: sheet=%s name=%s start_cell=%s columns=%d rows=%d",
            self._worksheet.title,
            name,
            start_cell,
            len(table.columns),
            len(table),
        )
        for column, header in enumerate(table.columns, start_column_number):
            self._worksheet.cell(start_row, column, header)
        for row_number, row in enumerate(table.to_rows(), start_row + 1):
            for column, header in enumerate(table.columns, 1):
                self._worksheet.cell(
                    row_number,
                    start_column_number + column - 1,
                    row.get(header, ""),
                )
        end_row = max(start_row + len(table.to_rows()), start_row + 1)
        end_column = start_column_number + len(table.columns) - 1
        # Excel の実テーブル範囲は、無関係なセルではなく見出し・データから計算します。
        ref = f"{start_cell.upper()}:{num_to_col(end_column)}{end_row}"
        excel_table = OpenPyXLTable(displayName=name, ref=ref)
        excel_table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        self._worksheet.add_table(excel_table)
        self._excel._mark_dirty()
        logger.debug(
            "create_table が完了: sheet=%s name=%s ref=%s",
            self._worksheet.title,
            name,
            ref,
        )
        return ExcelTable(self._excel, self._worksheet, name)

    @staticmethod
    def _ensure_python_table_name(name: str, usage: str) -> None:
        """Python が管理するテーブル名（``PY_T_`` 始まり）か確かめる。

        接頭辞は comken が補わない。接頭辞が無いまま作ると、コードに書いた
        文字と Excel 上の名前が食い違うため、ここで止める。
        """
        if name.startswith(Sheet.PY_TABLE_PREFIX):
            return
        raise ExcelError(
            f"テーブル名「{name}」は {Sheet.PY_TABLE_PREFIX} で始まっていません。\n"
            f"Python が作る・書き換えるテーブルは接頭辞込みで書いてください: {usage}"
        )

    @staticmethod
    def _validate_table_name(name: str) -> None:
        """Excel のテーブル名の制約に合っているか検証する。

        利用者が ``create_table`` に渡した名前をそのまま判定する。Excel が拒否する
        名前は openpyxl の例外からでは原因が分かりにくいため、ここで先に弾く。
        """
        if not name:
            raise _invalid_table_name_error(name)
        # Excel はテーブル名に空白・制御文字を許さない
        if any(ch.isspace() for ch in name):
            raise _invalid_table_name_error(name)
        # 先頭が数字だとセル参照と紛らわしい
        if name[0].isdigit():
            raise _invalid_table_name_error(name)
        # Excel がセル参照と解釈し得る形（A1, R1C1 など）を拒否する
        if _CELL_REFERENCE_PATTERN.fullmatch(name):
            raise _invalid_table_name_error(name)
        # Excel が許さない特殊文字を拒否する
        for character in name:
            if character in _FORBIDDEN_TABLE_CHARACTERS:
                raise _invalid_table_name_error(name)

    def write_value(self, cell: str, value: Any) -> None:
        """セルへ値を書き込む。"""
        self._ensure_display_sheet("write_value")
        self._worksheet[cell] = value
        self._excel._mark_dirty()
        logger.debug("write_value: sheet=%s cell=%s", self._worksheet.title, cell)

    def read_value(self, cell: str, *, force_com: bool = False) -> Any:
        """セルの値を読む。数式は計算結果を返す。

        ブックは ``data_only`` 以外の状態で開くため、メモリ上の ``cell.value`` は
        数式セルでは ``"=SUM(A1:A3)"`` という文字列になる。``read_value`` は
        数式セルでは保存済み計算値（無ければ COM で再計算）を返す。
        ``force_com=True`` でキャッシュを無視して Excel 実機で強制再計算させる。
        """
        self._ensure_display_sheet("read_value")
        raw = self._worksheet[cell].value
        is_formula = isinstance(raw, str) and raw.startswith("=")
        if not is_formula and not force_com:
            logger.debug(
                "read_value: キャッシュ済み値を返します: sheet=%s cell=%s",
                self._worksheet.title,
                cell,
            )
            return "" if raw is None else raw
        column, row = coordinate_from_string(cell)
        column_index = col_to_num(column)
        self._excel._ensure_open()
        if force_com:
            logger.debug(
                "read_value: force_com=True で COM へ昇格します: sheet=%s cell=%s",
                self._worksheet.title,
                cell,
            )
            rows = self._excel._read_range_with_com(
                self._worksheet.title, column_index, row, column_index, row
            )
            return rows[0][0] if rows else ("" if raw is None else raw)
        cached_rows, needs_com = self._excel._computed._cached_range(
            self._worksheet.title, column_index, row, column_index, row
        )
        if not needs_com and cached_rows:
            logger.debug(
                "read_value: 計算済みキャッシュから返します: sheet=%s cell=%s",
                self._worksheet.title,
                cell,
            )
            return cached_rows[0][0]
        logger.debug(
            "read_value: 未計算のため COM へ昇格します: sheet=%s cell=%s",
            self._worksheet.title,
            cell,
        )
        rows = self._excel._read_range_with_com(
            self._worksheet.title, column_index, row, column_index, row
        )
        return rows[0][0] if rows else ("" if raw is None else raw)

    def read_formula(self, cell: str) -> str:
        """セルの数式を読む。数式でなければ空文字を返す。

        ``read_value`` は計算結果を返すため、もう数式の判定には使えない。
        ワークシートの生の値を直接見る。
        """
        self._ensure_display_sheet("read_formula")
        value = self._worksheet[cell].value
        return value if isinstance(value, str) and value.startswith("=") else ""

    def write_range(self, cell_range: str, values: list[list[Any]]) -> None:
        """指定範囲へ二次元の値を書き込む。"""
        self._ensure_display_sheet("write_range")
        cells = self._worksheet[cell_range]
        if len(cells) != len(values) or any(
            len(row) != len(value_row) for row, value_row in zip(cells, values, strict=False)
        ):
            raise ValueError("指定範囲と values の行数・列数が一致しません。")
        for cell_row, value_row in zip(cells, values, strict=True):
            for cell, value in zip(cell_row, value_row, strict=True):
                cell.value = value
        self._excel._mark_dirty()
        logger.debug(
            "write_range: sheet=%s range=%s rows=%d",
            self._worksheet.title,
            cell_range,
            len(values),
        )

    def read_range(self, cell_range: str, *, force_com: bool = False) -> Table:
        """指定範囲の先頭行を見出しとして ``Table`` で読む。

        数式セルがある範囲では保存済み計算値、無ければ COM で再計算した値を返す。
        ``force_com=True`` でキャッシュを無視して Excel 実機で強制再計算させる。
        """
        self._ensure_display_sheet("read_range")
        # ``self._worksheet[cell_range]`` は範囲の形に関わらず常に素の tuple を
        # 返し、``.min_row`` 等は持たない（``MultiCellRange`` にはならない）。
        # 以前はこれを ``hasattr`` で判定していたため常に外れ、複数セルの範囲でも
        # 座標が全部 0 になり、数式セルを含む範囲で `worksheet.cell(row=0,
        # column=0)` → ``ValueError`` になっていた。``range_boundaries()`` で
        # 範囲文字列から直接座標を求める（1セルの範囲でも同じ形で返る）。
        # "A:A" のような行・列を指定しない範囲は境界が求まらず None になるため
        # 弾く（read_range は "A1:B10" のような完全な範囲だけを想定している）。
        min_col, min_row, max_col, max_row = range_boundaries(cell_range)
        if min_col is None or min_row is None or max_col is None or max_row is None:
            raise InvalidTableInputError(
                f"read_range には完全なセル範囲を指定してください（例: 'A1:B10'）: {cell_range!r}"
            )
        cells = list(
            self._worksheet.iter_rows(
                min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col
            )
        )
        has_formula = any(
            isinstance(cell.value, str) and cell.value.startswith("=")
            for row in cells
            for cell in row
        )
        logger.debug(
            "read_range: sheet=%s range=%s has_formula=%s force_com=%s",
            self._worksheet.title,
            cell_range,
            has_formula,
            force_com,
        )
        if has_formula or force_com:
            if force_com:
                rows = self._excel._read_range_with_com(
                    self._worksheet.title, min_col, min_row, max_col, max_row
                )
            else:
                cached_rows, needs_com = self._excel._computed._cached_range(
                    self._worksheet.title, min_col, min_row, max_col, max_row
                )
                if needs_com:
                    rows = self._excel._read_range_with_com(
                        self._worksheet.title, min_col, min_row, max_col, max_row
                    )
                else:
                    rows = cached_rows
        else:
            rows = [
                tuple("" if cell.value is None else cell.value for cell in row) for row in cells
            ]
        if not rows:
            return Table([], [])
        headers = [str(value) for value in rows[0]]
        data_rows = [dict(zip(headers, row, strict=True)) for row in rows[1:]]
        logger.debug(
            "read_range: sheet=%s range=%s headers=%d data_rows=%d",
            self._worksheet.title,
            cell_range,
            len(headers),
            len(data_rows),
        )
        return Table(headers, data_rows)

    @staticmethod
    def _validate_header_row(header_row: int) -> None:
        """``header_row`` が 1 始まりの行番号として妥当か確かめる。

        0 以下を渡すと、指定した行が黙って無視される（``Excel.read`` は 1 行目
        と同じ結果になり、``Sheet.iter_rows`` はシート外の行として 0 行で
        終わる）。利用者が指定した行を読めないまま進むのを防ぐため、
        ``Excel.read`` / ``Sheet.iter_rows`` / ``Sheet.read_column`` で同じ
        検査を行い、同じ文言で止める。
        """
        if header_row < 1:
            raise ExcelError(
                f"header_row は 1 以上で指定してください: {header_row}"
                "\n対処: 見出し行の行番号（1 始まり）を指定してください。"
            )

    def read_column(self, col: str, *, header_row: int = 1, force_com: bool = False) -> Table:
        """指定した1列だけを見出し付きで ``Table`` として読む。

        `read_range(f"{col}1:{col}{最終行}")` の「最終行を求めて範囲文字列を
        組み立てる」定型作業をまとめただけの薄いラッパー。最終行はシートの
        使用範囲（``max_row``）から求める。

        見出しが同じ列が複数本あるシート（例: 同時レッスンの「お客様ID」が
        列ごとに繰り返し出てくる）で、列を1本ずつ指定して読みたいときに使う。
        シート全体を ``read_range``/``read()`` すると同名見出しの重複で
        ``TableError`` になるが、1列ずつなら重複しないので通る。

            ids = sheet.read_column("G").column("お客様ID")
        """
        self._ensure_display_sheet("read_column")
        self._validate_header_row(header_row)
        return self.read_range(
            f"{col}{header_row}:{col}{self._worksheet.max_row}", force_com=force_com
        )

    def read_used_range(self) -> tuple[str, str]:
        """使用範囲の左上と右下のセル参照を返す。"""
        self._ensure_display_sheet("read_used_range")
        top_left = "A1"
        bottom_right = f"{num_to_col(self._worksheet.max_column)}{self._worksheet.max_row}"
        logger.debug(
            "read_used_range: sheet=%s range=%s:%s",
            self._worksheet.title,
            top_left,
            bottom_right,
        )
        return top_left, bottom_right

    def format(
        self,
        cell: str,
        *,
        bold: bool | None = None,
        italic: bool | None = None,
        size: int | None = None,
        name: str | None = None,
        color: str | None = None,
        number_format: str | None = None,
    ) -> None:
        """セルのフォントと表示形式を設定する。

        渡した引数だけ反映し、``None`` の項目は既存の値を変えない。**指定しない
        項目がリセットされることはない**ので、``bold`` だけ書き換えるつもりで
        ``size`` が初期値に戻る、といった事故が起きない。

        Args:
            cell: 対象のセル参照 (例: ``"A1"``)。
            bold: ``True`` で太字、``False`` で解除、``None`` で変更しない。
            italic: イタリック。``True`` / ``False`` / ``None``。
            size: フォントサイズ。``None`` のとき変更しない。
            name: フォント名。``None`` のとき変更しない。
            color: 16進数 6 桁の色 (``#`` 付きでも可)。``None`` のとき変更しない。
            number_format: セルの表示形式 (例: ``"0.00"``)。``None`` のとき変更しない。

        Raises:
            TypeError: セル参照が不正な場合。
        """
        self._ensure_display_sheet("format")
        target = self._worksheet[cell]
        font = copy(target.font)
        if bold is not None:
            font.bold = bold
        if italic is not None:
            font.italic = italic
        if size is not None:
            font.size = size
        if name is not None:
            font.name = name
        if color is not None:
            # ``#`` 付きの色指定も許容する（set_background と同じ）
            font.color = color.removeprefix("#")
        if any(value is not None for value in (bold, italic, size, name, color)):
            # 既存フォントの属性（太字・色など）を保ったまま反映するため、
            # 1つでもフォント指定があれば必ず書き戻す
            target.font = font
        if number_format is not None:
            target.number_format = str(number_format)
        self._excel._mark_dirty()
        logger.debug(
            "format: sheet=%s cell=%s bold=%s italic=%s size=%s name=%s color=%s number_format=%s",
            self._worksheet.title,
            cell,
            bold,
            italic,
            size,
            name,
            color,
            number_format,
        )

    def set_background(self, cell: str, color: str) -> None:
        """セルの背景色を設定する。"""
        self._ensure_display_sheet("set_background")
        self._worksheet[cell].fill = PatternFill("solid", fgColor=color.removeprefix("#"))
        self._excel._mark_dirty()
        logger.debug("set_background: sheet=%s cell=%s", self._worksheet.title, cell)

    def freeze_panes(self, cell: str) -> None:
        """指定セルより上・左の領域を固定表示する。"""
        self._ensure_display_sheet("freeze_panes")
        self._worksheet.freeze_panes = cell
        self._excel._mark_dirty()
        logger.debug("freeze_panes: sheet=%s cell=%s", self._worksheet.title, cell)

    def _ensure_display_sheet(self, operation: str) -> None:
        self._excel._ensure_open()
        if self.is_data_sheet:
            raise _data_sheet_access_error(self._worksheet.title, operation)

    def iter_rows(self, *, header_row: int = 1) -> Iterator[Row]:
        """シートの行を 1 行ずつ ``{列名: 値}`` の dict で返すイテレーター。

        ``read_range`` / ``read`` と違ってファイル全体をメモリに展開しないため、
        **行数が大きいシート（数万件以上）** ではこちらを使う。

        戻り値の形式:

        - 各 dict のキーは ``str(value)`` で見出しセルを変換したもの
          （``read_range`` のヘッダー行と同じ ``str(...)`` 規約）
        - 値は ``read_range`` の数式なし経路と同じ形（空セルは ``""``、
          それ以外はセルの値そのまま）
        - 数式セルは保存済みの計算値（openpyxl の ``data_only=True``）。
          計算値が保存されていない数式セルに当たったら ``ExcelError``
          （どのセルか、「Excel で開いて保存し直すか、
          ``read_range(force_com=True)`` を使ってください」）
        - 全部空の行（セル全が ``None`` または空文字 ``""``）は飛ばす
          （``read_only`` のストリームは宣言上の ``dimension`` に従って末尾に
          空行を報告することがあるため）

        制約:

        - ``Excel(path, read_only=True)`` で開いた Excel でしか使えない。
          ``read_only=False`` の Excel で呼ぶと ``ExcelError``
          （「``read_only=True`` で開いてください」）
        - ``with`` の中でだけ呼べる（``TableError``）
        - 表示用シート（``PY_`` 接頭辞無し）でしか使えない
          （データシートでは ``_ensure_display_sheet`` 由来のエラー）

        途中で ``break`` しても ``finally`` でストリーム Workbook を閉じるため、
        Windows でもファイルをリネームできる（キャッシュ版 Workbook ではないので
        ``Excel`` セッション内の他の ``read()`` 等は影響を受けない）。
        """
        self._ensure_display_sheet("iter_rows")
        if not self._excel._read_only:
            raise _iter_rows_requires_read_only_error()
        self._validate_header_row(header_row)
        # 見出し検証は **呼んだ時点で** 発火させる必要があるため、生成器ではなく
        # この時点で 2 本のストリーム Workbook を開き、見出しを読んで検証まで
        # 済ませる。検証中の例外は両 Workbook を閉じてから再送する
        # （閉じずに放置すると Windows で zip ハンドルがファイルに
        # 居座り、リネームすらできない）。
        workbook = self._excel._computed._open_single_stream_workbook(data_only=True)
        formula_workbook = self._excel._computed._open_single_stream_workbook(data_only=False)
        try:
            cached_sheet = workbook[self._worksheet.title]
            formula_sheet = formula_workbook[self._worksheet.title]
            cached_iter = cached_sheet.iter_rows(min_row=header_row, values_only=True)
            formula_iter = formula_sheet.iter_rows(min_row=header_row, values_only=True)
            headers = self._iter_rows_read_and_validate_header(
                cached_iter, formula_iter, header_row
            )
        except BaseException:
            workbook.close()
            formula_workbook.close()
            raise
        if headers is None:
            # ``header_row`` の行が無く（シート外）、または完全に空で
            # その下にもデータが無いときは 0 行で終わる。
            workbook.close()
            formula_workbook.close()
            return iter(())
        logger.debug(
            "Sheet.iter_rows: sheet=%s header_row=%d columns=%d",
            self._worksheet.title,
            header_row,
            len(headers),
        )
        # 見出し行を既に消費した cached_iter / formula_iter をそのまま引き継ぎ、
        # 残りの行を 1 行ずつ ``dict`` で流す。最後まで進めば / ``break`` すれば
        # ``finally`` で workbook が閉じられる。
        return self._iter_rows_yield(
            workbook,
            formula_workbook,
            cached_iter,
            formula_iter,
            headers,
            header_row + 1,
        )

    def _iter_rows_read_and_validate_header(
        self,
        cached_iter: Iterator[tuple[Any, ...]],
        formula_iter: Iterator[tuple[Any, ...]],
        header_row: int,
    ) -> list[str] | None:
        """``header_row`` の行そのものを見出しとして読み、検証する。

        戻り値:

        - ``list[str]``: 検証済みの見出し（列名のリスト）
        - ``None``: ``header_row`` の行が存在しない、または完全に空で
          その下にもデータ行が無い → 0 行で終わる

        ``header_row`` の行が完全に空（セル全が ``None`` または空文字 ``""``）
        だが、その下にデータ行がある場合は ``ExcelError`` を発火する
        （``header_row`` を黙って次の非空行へ流用しない）。
        """
        cached_row = next(cached_iter, None)
        # ``formula_iter`` は空行を消費しないので cached と 1:1 対応になるよう
        # 同期して読み進める。
        next(formula_iter, None)
        if cached_row is None:
            # ``header_row`` の行自体が無い → 0 行
            return None
        if ComputedValueReader._row_is_blank(cached_row):
            # 見出し行が完全に空。次にデータ行があるか確かめる
            next_cached = next(cached_iter, None)
            next(formula_iter, None)
            if next_cached is None:
                return None
            raise _iter_rows_blank_header_error(header_row)
        self._iter_rows_validate_header(cached_row, header_row)
        headers = [str(value) for value in cached_row]
        if len(headers) != len(set(headers)):
            raise TableError("列名は重複させられません。")
        return headers

    @staticmethod
    def _iter_rows_validate_header(cached_row: tuple[Any, ...], row_index: int) -> None:
        """見出し行のセルが ``None`` のときに ``ExcelError`` を発火する。"""
        for column_index, value in enumerate(cached_row, start=1):
            if value is None:
                cell_coord = f"{num_to_col(column_index)}{row_index}"
                raise _iter_rows_empty_header_error(cell_coord)

    def _iter_rows_yield(
        self,
        workbook: Workbook,
        formula_workbook: Workbook,
        cached_iter: Iterator[tuple[Any, ...]],
        formula_iter: Iterator[tuple[Any, ...]],
        headers: list[str],
        data_min_row: int,
    ) -> Iterator[Row]:
        """データ行を 1 行ずつ ``dict`` で ``yield`` する。

        ``workbook`` / ``formula_workbook`` は ``iter_rows()`` が開いたまま
        渡される。``StopIteration`` で消費し切ったとき、``break`` で抜けたとき、
        ``generator.close()`` が呼ばれたときのいずれでも ``finally`` で閉じるため、
        Windows でもファイルのリネームが当たる。
        """
        try:
            for row_index, cached_row in enumerate(cached_iter, start=data_min_row):
                formula_row = next(formula_iter, None)
                if ComputedValueReader._row_is_blank(cached_row):
                    continue
                self._iter_rows_check_uncalculated_formula(cached_row, formula_row, row_index)
                values = self._iter_rows_normalize_row(cached_row, headers)
                yield dict(zip(headers, values, strict=False))
        finally:
            workbook.close()
            formula_workbook.close()

    @staticmethod
    def _iter_rows_check_uncalculated_formula(
        cached_row: tuple[Any, ...],
        formula_row: tuple[Any, ...] | None,
        row_index: int,
    ) -> None:
        """``cached`` 側で ``None`` のセルが ``formula`` 側で数式なら ``ExcelError``。"""
        for column_index, value in enumerate(cached_row, start=1):
            if value is None:
                formula_value = (
                    formula_row[column_index - 1]
                    if formula_row is not None and column_index - 1 < len(formula_row)
                    else None
                )
                if isinstance(formula_value, str) and formula_value.startswith("="):
                    cell_coord = f"{num_to_col(column_index)}{row_index}"
                    raise _iter_rows_uncalculated_formula_error(cell_coord)

    @staticmethod
    def _iter_rows_normalize_row(
        cached_row: tuple[Any, ...],
        headers: list[str],
    ) -> list[Any]:
        """1 行のセル値を ``read_range`` の数式なし経路と同じ形（空欄 → ``""``）に整える。"""
        values = ["" if value is None else value for value in cached_row]
        if len(values) < len(headers):
            values.extend([""] * (len(headers) - len(values)))
        elif len(values) > len(headers):
            values = values[: len(headers)]
        return values


def _iter_rows_requires_read_only_error() -> ExcelError:
    """``Sheet.iter_rows`` を ``read_only=False`` の Excel で呼んだときの文言。"""
    return ExcelError(
        "Sheet.iter_rows は read_only=True で開いた Excel でのみ使えます。"
        "\n対処: Excel(path, read_only=True) で開いてください。"
    )


def _iter_rows_empty_header_error(cell_coord: str) -> ExcelError:
    """``Sheet.iter_rows`` の「見出し行に空セル」文言。"""
    return ExcelError(
        f"ヘッダー行に空のセルがあります: {cell_coord}"
        "\nExcel の見出し行の空セルを埋めてからもう一度実行してください。"
    )


def _iter_rows_blank_header_error(row_number: int) -> ExcelError:
    """``Sheet.iter_rows`` の「``header_row`` の行が完全に空」の文言。

    指定行がセル全で ``None`` または空文字 ``""`` のまま、その下に
    データ行があるときに発火する。「指定行は空だが、続く行がデータだから
    黙って次の非空行を見出しに使う」という振る舞いをしないための防御。
    """
    return ExcelError(
        f"見出し行（{row_number} 行目）が空です。"
        "\n対処: header_row= の指定行に見出しがあるか確認してください。"
    )


def _iter_rows_uncalculated_formula_error(cell_coord: str) -> ExcelError:
    """``Sheet.iter_rows`` の「未計算の数式セル」文言。"""
    return ExcelError(
        f"未計算の数式セルがあります: {cell_coord}"
        "\n対処: Excel で開いて保存し直すか、read_range(force_com=True) を使ってください。"
    )
