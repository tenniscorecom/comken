"""comken/toolbox/excel/computed.py — Excel の数式計算結果読み取り。

``Excel`` が内部で使う。利用者は直接使わない（``toolbox/excel/__init__.py`` の
``__all__`` にも入れていない）。``Excel`` 側の状態（作業ファイル・ストリーム
Workbook キャッシュなど）を参照するため、コンポジションで ``Excel`` インスタンス
への参照を持つ。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
from openpyxl.worksheet.worksheet import Worksheet

from comken.core.timer import measure
from comken.exceptions import ExcelError

if TYPE_CHECKING:
    from comken.toolbox.excel.workbook import Excel

logger = logging.getLogger(__name__)


def load_workbook_or_explain(
    working_path: Path, path: Path, *, read_only: bool = False, data_only: bool = False
) -> Workbook:
    """openpyxl でブックを開く。Excel のファイルとして読めなければ ``ExcelError``。

    中身が CSV のファイルや 0 バイトのファイルは、openpyxl から ``BadZipFile`` などの
    英語の例外になり、どのファイルが悪いのか分からないため言い換える。
    ``path`` は利用者が渡した元のパス（作業コピーではなく、こちらをメッセージに出す）。
    """
    try:
        return load_workbook(
            working_path,
            read_only=read_only,
            data_only=data_only,
            keep_vba=path.suffix.casefold() in {".xlsm", ".xltm"},
        )
    except (BadZipFile, InvalidFileException) as error:
        raise ExcelError(
            f"Excel のファイルとして開けません: {path}\n"
            "対処: Excel で開けるか確かめてください。中身が CSV なのに拡張子だけ .xlsx の"
            "ファイルや、0 バイトのファイル、保存の途中で壊れたファイルはこうなります。"
        ) from error


def _read_rectangle(
    sheet: Any, min_col: int, min_row: int, max_col: int, max_row: int
) -> list[tuple[Any, ...]]:
    """範囲の値を、シートを頭から 1 回だけ流して読む。行と列の数は範囲どおりにそろえる。

    読み取り専用（ストリーム）のシートの ``cell()`` は、呼ぶたびにシートを先頭から
    読み直す。1 セルずつ取ると「セル数 × 行数」の時間がかかり、数式のある 200 行の
    表でも 90 秒、5 万行では終わらなかった（2026-12-25 実測）。
    """
    width = max_col - min_col + 1
    height = max_row - min_row + 1
    rows = [
        tuple(row) + (None,) * (width - len(row))
        for row in sheet.iter_rows(
            min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col, values_only=True
        )
    ]
    # 範囲の終わりの方に行が無いと、その分は返ってこないので空の行で埋める
    return rows[:height] + [(None,) * width] * (height - len(rows))


def is_formula(value: object) -> bool:
    """openpyxl で読んだセルの値が数式か。

    配列数式とデータテーブルは、文字列ではなく専用の型で返る。
    """
    if isinstance(value, ArrayFormula | DataTableFormula):
        return True
    return isinstance(value, str) and value.startswith("=")


class ComputedValueReader:
    """``Excel`` から委譲される数式計算結果の読み取り。

    ``Excel._computed`` として保持され、``Excel`` のメソッド内で ``self._excel``
    経由で状態（``_working_path`` / ``_workbook`` / ``_is_dirty`` など）を操作する。
    """

    def __init__(self, excel: Excel) -> None:
        """Excel インスタンスへの参照だけを持つ。状態は ``_excel`` 側（作業ファイル等）が持つ。"""
        self._excel = excel

    @measure
    def _read_computed_rows(self, sheet_name: str, min_row: int = 2) -> list[tuple[Any, ...]]:
        """数式の計算結果を行単位で読む。未計算の数式がある場合だけCOMへ昇格する。

        公開 API の ``read()`` が内部で使う薄いヘルパー。下流のテストや COM 経由
        の ``read_row_values()`` との橋渡し用。``read()`` ではなく行タプルを
        直接欲しいときだけ利用する想定（通常は ``read()`` を使う）。
        """
        self._excel._ensure_open()
        rows, needs_com = self._cached_rows(sheet_name, min_row)
        if not needs_com:
            logger.debug(
                "_read_computed_rows: キャッシュ済み値で返します: sheet=%s min_row=%d rows=%d",
                sheet_name,
                min_row,
                len(rows),
            )
            return rows
        # 書込み後の計算読取りでも、後続処理が例外なら元ファイルを変えない。
        # COMへ同期する先を一時コピーへ切り替えてから保存する。
        logger.debug(
            "_read_computed_rows: COM へ昇格して再計算します: sheet=%s min_row=%d rows=%d",
            sheet_name,
            min_row,
            len(rows),
        )
        if self._excel._is_dirty:
            self._excel._prepare_com_working_copy()
        self._excel._sync_working_file()
        from comken.toolbox.windows.excel_com import ExcelCOMHandler

        with ExcelCOMHandler(self._excel._working_path, local_copy_threshold_mb=0) as excel_com:
            return excel_com.read_row_values(sheet_name, min_row)

    def _open_stream_workbook(self, *, data_only: bool) -> Workbook:
        """openpyxl の read_only ストリーム Workbook を遅延オープンして返す。

        zip を一度しか読まないよう Workbook をキャッシュし、``close()`` で閉じる。
        ``data_only`` の違いで別インスタンスを保持する。``_reload_workbook``
        のタイミングで破棄される。
        """
        cache = (
            self._excel._stream_workbook_data_only if data_only else self._excel._stream_workbook
        )
        # 既に開いているものを使い回す。zip を読む回数を増やさないため。
        if cache is not None:
            logger.debug("_open_stream_workbook: キャッシュを返します: data_only=%s", data_only)
            return cache
        workbook = load_workbook_or_explain(
            self._excel._working_path, self._excel.path, read_only=True, data_only=data_only
        )
        if data_only:
            self._excel._stream_workbook_data_only = workbook
        else:
            self._excel._stream_workbook = workbook
        logger.debug(
            "_open_stream_workbook: 新しいストリーム Workbook を開きました: data_only=%s path=%s",
            data_only,
            self._excel._working_path,
        )
        return workbook

    def _open_single_stream_workbook(self, *, data_only: bool) -> Workbook:
        """``_open_stream_workbook`` と同じ形式で、ただし **キャッシュしない** Workbook を開く。

        ``Sheet.iter_rows`` のように generator の ``close()`` / ``break`` で
        zip ハンドルを解放したい場面でだけ使う。共有キャッシュを閉じてしまうと
        ``read()`` など同じ ``Excel`` セッション内の後続呼び出しで「閉じた zip を
        使おうとする」例外になるため、ダウンロード時点で別インスタンスにして
        ``try/finally`` でこちら側だけが閉じるようにする。
        """
        workbook = load_workbook_or_explain(
            self._excel._working_path, self._excel.path, read_only=True, data_only=data_only
        )
        logger.debug(
            "_open_single_stream_workbook: 新しいストリーム Workbook を開きました: "
            "data_only=%s path=%s",
            data_only,
            self._excel._working_path,
        )
        return workbook

    def _cached_rows(self, sheet_name: str, min_row: int) -> tuple[list[tuple[Any, ...]], bool]:
        """キャッシュ値と数式を並べ、値がない数式だけをCOM昇格対象にする。

        ``read_only`` の Excel で ``_read_computed_rows`` だけを呼ぶ経路では
        通常 Workbook を開かず、openpyxl のストリーム読みだけで値を取り出す。
        数式が1つもないブックでは ``data_only=False`` の Workbook を開かない。
        作業ファイルが今の内容を持っていないとき（``_reads_from_memory``）は
        メモリ上の Workbook を読む。
        """
        if self._excel._reads_from_memory():
            logger.debug(
                "_cached_rows: メモリから読みます: sheet=%s min_row=%d",
                sheet_name,
                min_row,
            )
            return self._cached_rows_from_memory(sheet_name, min_row)
        logger.debug(
            "_cached_rows: ストリームから読みます: sheet=%s min_row=%d",
            sheet_name,
            min_row,
        )
        return self._cached_rows_from_stream(sheet_name, min_row)

    def _cached_rows_from_memory(
        self, sheet_name: str, min_row: int
    ) -> tuple[list[tuple[Any, ...]], bool]:
        """書き込み直後／新規ブック用: メモリ上の Workbook を読んで値と数式を返す。

        ``Worksheet.iter_rows(values_only=True)`` で行ごとに値を流し、セル単位の
        ``cell(row, column)`` 呼び出しを避けてオブジェクト生成コストを抑える。
        空行（全セルが ``None`` または空文字）はストリーム段階で落とす。
        """
        self._excel._ensure_normal_workbook()
        assert self._excel._workbook is not None
        formula_sheet = self._excel._workbook[sheet_name]
        rows: list[tuple[Any, ...]] = []
        needs_com = False
        for formula_row in formula_sheet.iter_rows(min_row=min_row, values_only=True):
            row_tuple = tuple(formula_row)
            if self._row_is_blank(row_tuple):
                # 空行は tuple 化せずにスキップ
                continue
            rows.append(row_tuple)
            for value in row_tuple:
                # メモリ上の数式は計算結果を持たないので、Excel で再計算する
                if is_formula(value):
                    needs_com = True
        logger.debug(
            "_cached_rows_from_memory: sheet=%s min_row=%d rows=%d needs_com=%s",
            sheet_name,
            min_row,
            len(rows),
            needs_com,
        )
        return rows, needs_com

    def _cached_rows_from_stream(
        self, sheet_name: str, min_row: int
    ) -> tuple[list[tuple[Any, ...]], bool]:
        """通常時（read_only 含む）はストリームで読む。

        ``ReadOnlyWorksheet.iter_rows(values_only=True)`` で行ごとに値を流す。
        ``cell(row, column)`` でセルを1つずつ指すと ReadOnlyWorksheet が毎回
        先頭から走査し直すため、行 × 列で二乗になる。イテレータなら前から1度
        だけ流すので線形で済む。

        セル値が ``None`` のときだけ ``data_only=False`` の Workbook を遅延
        オープンして数式かどうかを判定するため、**数式が無いブックでは zip を
        1 度しか読まない**。判定後に改めて数式側も ``iter_rows`` で同じ行から
        流し、同じ位置のセルを突き合わせる。

        ``_open_stream_workbook()`` が返す Workbook はここでは閉じない。
        `self._excel._stream_workbook` / `self._excel._stream_workbook_data_only` に
        キャッシュされ、同じ ``Excel`` セッション内の複数回の呼び出しで
        使い回される前提のため（zip を毎回読み直さないための仕組み）。
        ここで閉じると、次に呼ばれたときキャッシュが閉じた zip を指したまま
        返り、"Attempt to use ZIP archive that was already closed" になる。
        実際に閉じるのは ``Excel.close()``（``with`` を抜けるとき）。
        """
        cached_workbook = self._open_stream_workbook(data_only=True)
        cached_sheet = cached_workbook[sheet_name]
        rows, row_indices, any_none = self._collect_cached_rows(cached_sheet, min_row)
        if not any_none:
            logger.debug(
                "_cached_rows_from_stream: None セルが無いので数式判定をスキップ: sheet=%s rows=%d",
                sheet_name,
                len(rows),
            )
            return rows, False
        logger.debug(
            "_cached_rows_from_stream: None セルがあるため数式判定を行います: sheet=%s rows=%d",
            sheet_name,
            len(rows),
        )
        formula_workbook = self._open_stream_workbook(data_only=False)
        formula_sheet = formula_workbook[sheet_name]
        return self._mark_uncalculated_formulas(rows, row_indices, formula_sheet, min_row)

    @staticmethod
    def _collect_cached_rows(
        cached_sheet: Worksheet, min_row: int
    ) -> tuple[list[tuple[Any, ...]], list[int], bool]:
        """``data_only=True`` の値を ``min_row`` から流し、空行は捨てる。

        「ストリーム段階」で落とす: ``iter_rows`` から yield された行を
        tuple 化して空行（全セルが ``None`` または空文字）か判定し、空なら
        メモリに積まずにスキップする。 ``0`` / ``False`` は値として残す。
        Excel の ``dimension`` が膨らんだブックでも、不要な tuple や dict を
        残さずに線形時間で返せる。

        あわせて、残した各行が ``iter_rows(min_row=min_row)`` の何番目
        （0始まり）だったかを ``row_indices`` として返す。数式側ストリーム
        （空行を捨てない）と突き合わせるとき、空行を挟んだ行がズレたまま
        ``zip`` されるのを防ぐために使う（``_mark_uncalculated_formulas``）。
        """
        rows: list[tuple[Any, ...]] = []
        row_indices: list[int] = []
        any_none = False
        cached_stream = cached_sheet.iter_rows(min_row=min_row, values_only=True)
        for index, cached_row in enumerate(cached_stream):
            row_tuple = tuple(cached_row)
            if ComputedValueReader._row_is_blank(row_tuple):
                # 空行はメモリに積まずにスキップ
                continue
            rows.append(row_tuple)
            row_indices.append(index)
            if not any_none:
                for value in row_tuple:
                    if value is None:
                        any_none = True
                        break
        return rows, row_indices, any_none

    @staticmethod
    def _mark_uncalculated_formulas(
        rows: list[tuple[Any, ...]],
        row_indices: list[int],
        formula_sheet: Worksheet,
        min_row: int,
    ) -> tuple[list[tuple[Any, ...]], bool]:
        """数式側ストリームを流し、``rows`` の None セルのうち数式を ``needs_com`` に積む。

        ``rows`` は ``_collect_cached_rows`` が空行を捨てたあとの行なので、
        素直に ``formula_sheet.iter_rows()`` と ``zip`` すると、空行を1つでも
        挟んだ時点で以降のすべての行がズレて突き合わさる（別の行同士を
        比較してしまう）。``row_indices`` に記録された絶対位置まで
        formula 側ストリームを1本の forward イテレータで進めることで、
        ストリームを読み直さず（線形時間のまま）位置を合わせる。
        """
        new_rows: list[tuple[Any, ...]] = []
        needs_com = False
        formula_stream = enumerate(formula_sheet.iter_rows(min_row=min_row, values_only=True))
        next_index = -1
        formula_row: tuple[Any, ...] = ()
        for cached_row, target_index in zip(rows, row_indices, strict=True):
            while next_index < target_index:
                next_index, raw_formula_row = next(formula_stream)
                formula_row = tuple(raw_formula_row)
            # cached 側と formula 側で行長が違う場合（末尾の空セル等）に
            # 備えて cached 側に合わせる。
            formula_tuple = formula_row
            if len(formula_tuple) < len(cached_row):
                formula_tuple = formula_tuple + (None,) * (len(cached_row) - len(formula_tuple))
            new_row: list[Any] = []
            for cached_value, formula_value in zip(cached_row, formula_tuple, strict=False):
                if cached_value is None and is_formula(formula_value):
                    # 未計算の数式セル: COM で再計算する
                    needs_com = True
                new_row.append(cached_value)
            new_rows.append(tuple(new_row))
        return new_rows, needs_com

    @staticmethod
    def _row_is_blank(values: Any) -> bool:
        """行の全セルが「空」（``None`` または空文字 ``""``）かを返す。

        Excel の ``dimension`` は書式の残ったセルにも広がるため、宣言された
        範囲をそのまま信じると思わぬ数の空行が返る（症状: 2000 行のブックから
        30 万行返る）。 ``0`` や ``False`` は値として残す（数値の 0 を落とすと
        集計が狂うため）。共通判定をここに集約する。
        """
        return all(value is None or value == "" for value in values)

    def _cached_range(
        self, sheet_name: str, min_col: int, min_row: int, max_col: int, max_row: int
    ) -> tuple[list[tuple[Any, ...]], bool]:
        """実テーブル範囲の保存済み計算値と、COM再計算の要否を返す。

        ``_open_stream_workbook()`` が返す Workbook はここでは閉じない。
        `_cached_rows_from_stream()` と同じ理由（キャッシュされた Workbook を
        同一セッション内で使い回すため）で、閉じるのは ``Excel.close()`` に任せる。
        """
        if self._excel._reads_from_memory():
            # 書き込み直後・新規ブックはメモリ上の Workbook を読む。メモリ上の
            # 数式には計算結果が入っていないので、数式があれば COM へ昇格する。
            self._excel._ensure_normal_workbook()
            assert self._excel._workbook is not None
            formula_sheet = self._excel._workbook[sheet_name]
            rows = [
                tuple(
                    formula_sheet.cell(row=row_number, column=column).value
                    for column in range(min_col, max_col + 1)
                )
                for row_number in range(min_row, max_row + 1)
            ]
            needs_com = any(is_formula(value) for row in rows for value in row)
            logger.debug(
                "_cached_range: メモリから読みました: sheet=%s rows=%d needs_com=%s",
                sheet_name,
                len(rows),
                needs_com,
            )
            return rows, needs_com
        cached_workbook = self._open_stream_workbook(data_only=True)
        # 保存済みの計算値を読む。空のセル（None）だけ、数式側のブックで
        # 「計算済みの値が無い数式なのか、ただの空なのか」を確かめる。
        # 数式側のブックは空のセルがあったときだけ開くので、空の無い表は
        # zip を 1 度しか読まない。
        rows = _read_rectangle(cached_workbook[sheet_name], min_col, min_row, max_col, max_row)
        blanks = [
            (row_index, column_index)
            for row_index, row in enumerate(rows)
            for column_index, value in enumerate(row)
            if value is None
        ]
        needs_com = False
        if blanks:
            formula_workbook = self._open_stream_workbook(data_only=False)
            formula_rows = _read_rectangle(
                formula_workbook[sheet_name], min_col, min_row, max_col, max_row
            )
            needs_com = any(
                is_formula(formula_rows[row_index][column_index])
                for row_index, column_index in blanks
            )
        logger.debug(
            "_cached_range: ストリームから読みました: sheet=%s rows=%d needs_com=%s",
            sheet_name,
            len(rows),
            needs_com,
        )
        return rows, needs_com
