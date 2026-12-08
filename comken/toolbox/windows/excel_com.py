"""comken/toolbox/windows/excel_com.py — pywin32 経由の Excel COM 操作

openpyxl では対応できない以下の操作に使う:

- 数式の計算結果を読む（CalculateFull で再計算してから取得）
- VBA マクロを実行する
- Power Query などの外部データ接続を更新する
- パスワード付きで保存する

通常の Excel 読み書きは excel の Excel（openpyxl）を使うこと。
"""

# 定義中のハンドラー自身を戻り値の型注釈に使うため、注釈の評価を遅延する。
from __future__ import annotations

import logging
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import win32com.client

from comken.core.columns import column_number
from comken.core.files.base import FileBase
from comken.core.files.ops import copy_to_local_if_large
from comken.core.table.model import Table
from comken.core.timer import measure
from comken.exceptions import (
    ComkenFileNotFoundError,
    ExcelApplicationNotAvailableError,
    ExcelError,
)
from comken.exceptions.tables import coerce_to_str
from comken.runtime import dry_run_log, is_dry_run

logger = logging.getLogger(__name__)


class FileFormat:
    """``Workbook.SaveAs`` に渡す Excel の保存形式定数。"""

    XLSX = 51
    XLSM = 52
    XLTM = 53
    XLTX = 54
    XLSB = 50
    XLS = 56
    CSV = 6


# Workbook.Connections の Type。Power Query の接続はこの種類になる。
_XL_CONNECTION_TYPE_OLEDB = 1

_SUFFIX_TO_FORMAT = {
    ".xlsx": FileFormat.XLSX,
    ".xlsm": FileFormat.XLSM,
    ".xltm": FileFormat.XLTM,
    ".xltx": FileFormat.XLTX,
    ".xlsb": FileFormat.XLSB,
    ".xls": FileFormat.XLS,
    ".csv": FileFormat.CSV,
}


class ExcelCOMHandler(FileBase):
    """win32com を使った Excel 操作クラス。

    openpyxl では対応できない以下の操作に使う:
        - 数式の計算結果を読む（CalculateFull で再計算してから取得）
        - VBA マクロを実行する
        - Power Query などの外部データ接続を更新する
        - パスワード付きで保存する

    """

    SUFFIXES = (".xlsx", ".xlsm", ".xlsb", ".xls", ".xltx", ".xltm")

    def __init__(
        self,
        path: str | Path,
        password: str = "",
        headers: list[str] | None = None,
        local_copy_threshold_mb: float = 10,
    ) -> None:
        """
        Args:
            path: Excel ファイルのパス。
            password: 読み取りパスワード（パスワード保護されたファイルを開く場合）。
            headers: ヘッダー行がない Excel の場合に、列名のリストをここで付ける。
                     指定すると ``read()`` は全行をデータとして読む。
            local_copy_threshold_mb: この MB 以上のファイルはローカルにコピーしてから開く。
                NAS やネットワークドライブのファイルが遅い・不安定な場合に有効。
                0 を指定するとローカルコピーを無効化できる
                （社内ルールでローカルコピーが禁止されている環境向け。
                Excel と挙動を揃えるためのオプトアウト）。
                マクロ起動が UNC / 共有サーバー上のファイルを参照する場合、
                コピー元では見つからないことがある。そのときは
                ``local_copy_threshold_mb=0`` を指定して元の場所で開く。
        """
        super().__init__(path)
        self._original_path = self._path
        if not self._original_path.exists():
            raise ComkenFileNotFoundError(
                "Excel ファイル",
                self._original_path,
                "パスが正しいか、ファイルが存在するかを確認してください。",
            )
        # save() は元ファイルへ保存するので、コピーで開いたかどうかは _working_path と
        # _original_path を比べることで判別する。
        self._working_path, self._tmp = copy_to_local_if_large(
            self._original_path, local_copy_threshold_mb
        )
        self._headers = headers
        # COM オブジェクトは型を持たず、閉じたあとは None になる（Access と同じ）
        self._wb: Any = None
        # DispatchEx は常に新規の Excel プロセスを起動する。
        # Dispatch だとユーザーが開いている Excel に接続してしまい、
        # Visible=False で画面を消したり close() の Quit で相手のブックを閉じる事故が起きる
        try:
            self._excel: Any = win32com.client.DispatchEx("Excel.Application")
        except Exception as e:
            # Excel が入っていない PC では com_error がそのまま出て原因が分からない
            self._cleanup_tmp()
            raise ExcelApplicationNotAvailableError(self.path, e) from e
        try:
            self._excel.Visible = False
            self._excel.DisplayAlerts = False
            # 外部リンクを持つブックを開いたときの「リンクを更新しますか」ダイアログで
            # 無人実行が止まるのを防ぐ（DisplayAlerts では抑制されない）
            self._excel.AskToUpdateLinks = False
            kwargs = {"Filename": str(self._working_path.resolve())}
            if password:
                kwargs["Password"] = password
            self._wb = self._excel.Workbooks.Open(**kwargs)
            self._excel.CalculateFull()
        except Exception:
            # COM の設定や Open に失敗すると with に入れないため、ここで確実に終了する。
            # Quit 自体の失敗で、本来の初期化エラーを隠さない。
            try:
                self._excel.Quit()
            except Exception:
                logger.warning("初期化失敗後の Excel 終了に失敗しました", exc_info=True)
            finally:
                self._excel = None
                # 初期化失敗時も一時コピーは片付けておく
                self._cleanup_tmp()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _sheet(self, name: str) -> Any:
        """シートオブジェクトを返す。"""
        return self._wb.Sheets(coerce_to_str(name, "sheet_name", stacklevel=3))

    @measure
    def read_cell(self, sheet_name: str, row: int, col: int | str) -> Any:
        """セルの値を返す（数式の計算結果）。

        Args:
            sheet_name: シート名。
            row: 行番号（1始まり）。
            col: 列番号（1始まり）または列記号（"A" / "AA"）。
        """
        return self._sheet(sheet_name).Cells(int(row), column_number(col)).Value

    @measure
    def write_cell(self, sheet_name: str, row: int, col: int | str, value: Any) -> None:
        """セルに値を書き込む。

        Args:
            sheet_name: シート名。
            row: 行番号（1始まり）。
            col: 列番号（1始まり）または列記号（"A" / "AA"）。
            value: 書き込む値。
        """
        self._sheet(sheet_name).Cells(int(row), column_number(col)).Value = value

    @measure
    def read_row_values(self, sheet_name: str, min_row: int = 2) -> list[tuple[Any, ...]]:
        """指定シートの行データをタプルのリストで返す。

        Args:
            sheet_name: シート名。
            min_row: 読み始める行番号（デフォルト: 2 でヘッダーをスキップ）。

        Returns:
            各行を値のタプルにしたリスト。
        """
        ws = self._sheet(sheet_name)
        last_row = self.last_row(sheet_name)
        last_col = ws.UsedRange.Column + ws.UsedRange.Columns.Count - 1
        return _block_values(ws, int(min_row), last_row, last_col)

    @measure
    def read_block(
        self, sheet_name: str, min_col: int, min_row: int, max_col: int, max_row: int
    ) -> list[tuple[Any, ...]]:
        """指定シートの矩形範囲だけを計算済みの値で返す。"""
        return _range_values(
            self._sheet(sheet_name), int(min_row), int(min_col), int(max_row), int(max_col)
        )

    @measure
    def read(self, sheet_name: str, *, header_row: int = 1) -> Table:
        """ヘッダー行をキーにした ``Table`` を返す。

        ヘッダー行がないファイルは ``ExcelCOMHandler(path, headers=[...])`` で
        列名を指定すること。

        Args:
            sheet_name: シート名。
            header_row: ヘッダーが存在する行番号（デフォルト: 1）。
                ``__init__`` で ``headers`` を指定した場合は無視される。

        Returns:
            シートの内容を表す ``Table``。全セルが空の行は除外される。

        Raises:
            ExcelError: ヘッダー行に空のセルがある場合（``headers`` 未指定時のみ）、
                または ``headers`` の列数がシートの列数より少ない場合。
        """
        ws = self._sheet(sheet_name)
        last_row = self.last_row(sheet_name)
        last_col = ws.UsedRange.Column + ws.UsedRange.Columns.Count - 1
        if self._headers is not None:
            if last_col > len(self._headers):
                raise ExcelError(
                    f"headers の列数（{len(self._headers)}列）がシートの列数"
                    f"（{last_col}列）より少ないため、"
                    "はみ出した列のデータが失われます。\n"
                    "headers にすべての列名を指定してください。"
                    "\n対処: headers にすべての列名を指定してください。"
                )
            data_rows = [
                # headers が実データ列より多い場合は、従来どおり余った見出しを含めない。
                dict(zip(self._headers, row, strict=False))
                for row in _block_values(ws, 1, last_row, last_col)
                if not all(c is None for c in row)
            ]
            return Table(list(self._headers), data_rows)
        header_row = int(header_row)
        header_values = _block_values(ws, header_row, header_row, last_col)
        file_headers = list(header_values[0]) if header_values else []
        if not file_headers or all(h is None for h in file_headers):
            return Table([], [])  # 空シート（Excel 側と挙動を揃える）
        none_cols = [i + 1 for i, h in enumerate(file_headers) if h is None]
        if none_cols:
            raise ExcelError(
                f"ヘッダー行に空のセルがあります。列番号: {none_cols}\n"
                "Excelの1行目（ヘッダー行）を確認してください。"
                "\n対処: Excel の1行目（見出し行）の空欄を直す。"
                "テーブル定義範囲が狭すぎないか、データシートと表示用シートの取り違えがないか確認してください。"
            )
        data_rows = [
            dict(zip(file_headers, row, strict=False))
            for row in _block_values(ws, header_row + 1, last_row, last_col)
        ]
        return Table(file_headers, data_rows)

    @measure
    def last_row(self, sheet_name: str) -> int:
        """データが存在する最終行の行番号を返す。

        UsedRange を使うため、数式が入ったセルも含めて正確に最終行を取得できる。

        Args:
            sheet_name: シート名。

        Returns:
            最終行の行番号（1始まり）。
        """
        ws = self._sheet(sheet_name)
        return ws.UsedRange.Row + ws.UsedRange.Rows.Count - 1

    @measure
    def run_macro(self, macro_name: str) -> None:
        """VBA マクロを実行する。

        Args:
            macro_name: 実行するマクロ名。"モジュール名.プロシージャ名" の形式で指定する。
                        例: "Module1.UpdateData"
        """
        try:
            self._excel.Run(str(macro_name))
        except Exception as e:
            raise ExcelError(
                f"VBA マクロの実行に失敗しました: {macro_name}\n"
                f"Excel のマクロ名と内容を確認してください。（詳細: {e}）"
                "\n対処: Excel をすべて閉じて再実行してください。"
                "続く場合は管理者へ連絡してください。"
            ) from e

    @measure
    def refresh_all(self) -> None:
        """Power Query などの外部データ接続をすべて更新し、終わるまで待つ。

        Excel の「データ → すべて更新」と同じ。更新結果を残すには ``save()`` を呼ぶこと。

        バックグラウンド更新が有効な接続は、更新を待たずに処理が戻る。しかも
        ``DisplayAlerts=False`` のため、更新に失敗しても何も出ず古いデータのまま進む。
        それを防ぐため、更新している間だけバックグラウンド更新を止め、
        終わったら元の設定へ戻す（戻さないと ``save()`` で設定が変わったまま保存される）。

        Raises:
            ExcelError: 更新に失敗した場合（参照先のファイルが無い、権限が無いなど）。
        """
        background_connections = [
            connection
            for connection in self._wb.Connections
            if connection.Type == _XL_CONNECTION_TYPE_OLEDB
            and connection.OLEDBConnection.BackgroundQuery
        ]
        for connection in background_connections:
            connection.OLEDBConnection.BackgroundQuery = False
        try:
            self._wb.RefreshAll()
            self._excel.CalculateUntilAsyncQueriesDone()
        except Exception as e:
            raise ExcelError(
                f"データの更新（すべて更新）に失敗しました: {self._original_path}\n"
                f"（詳細: {e}）"
                "\n対処: Excel でファイルを開き「データ → すべて更新」を実行して、"
                "どのクエリで止まるかを確認してください。"
                "参照先のファイル・フォルダの場所や権限が変わっていないかも確認してください。"
            ) from e
        finally:
            for connection in background_connections:
                connection.OLEDBConnection.BackgroundQuery = True

    @measure
    def save(self) -> None:
        """元のファイルに上書き保存する。

        NAS 上のファイルをローカルコピーして開いている場合も、保存先は元のファイル
        （一時コピーに保存すると close() でコピーごと消えるため）。
        動作は Excel.save() と同じ考え方（開いた場所ではなく、元の場所へ保存）。
        close() は保存せずに閉じる（SaveChanges=False）ため、
        write_cell での変更を残す場合は必ず呼ぶこと。

        Raises:
            ExcelError: 保存先の拡張子がワークブックの形式と食い違う場合。
        """
        original = Path(self._original_path)
        if is_dry_run():
            dry_run_log("Excel を保存: %s", original)
            return
        if self._working_path == original:
            # そのまま開いているケース。Save() で上書き。
            self._wb.Save()
            return
        # ローカルコピーで開いているときは SaveAs で元ファイルへ。
        # FileFormat を明示しないと xlOpenXMLWorkbook 固定になり、.xlsm などの
        # マクロ付きブックが壊れるため、同じパスへの上書きは避ける。
        file_format = self._wb.FileFormat
        suffix_format = _SUFFIX_TO_FORMAT.get(original.suffix.lower())
        if suffix_format is not None and suffix_format != file_format:
            raise ExcelError(
                f"保存先の拡張子（{original.suffix}）が元ファイルの形式と一致しません。\n"
                "形式を変換して保存する場合は file_format 引数で FileFormat 定数を"
                "指定してください。（例: file_format=FileFormat.CSV）"
            )
        self._wb.SaveAs(str(original), FileFormat=file_format)
        # SaveAs 後は開いているブック自体が元ファイルへ切り替わる。
        # 次回の save() は同じファイルに対する Save() にする。
        self._working_path = original

    @measure
    def save_as(
        self,
        path: str | Path,
        read_pw: str = "",
        write_pw: str = "",
        file_format: int | None = None,
    ) -> None:
        """ファイルを別名で保存する。パスワードを設定できる。

        Args:
            path: 保存先のパス。
            read_pw: 読み取りパスワード（省略可）。
            write_pw: 書き込みパスワード（省略可）。
            file_format: FileFormat 定数（例: FileFormat.CSV）。
                         省略すると元ファイルと同じ形式で保存する。

        Raises:
            ExcelError: 保存先の拡張子が元ファイルの形式と食い違う場合
                        （file_format 未指定時のみ）。
        """
        save_path = Path(path).resolve()
        if file_format is None:
            file_format = self._wb.FileFormat
            # 拡張子と中身の形式がズレたファイルは Excel で開くときに警告が出るため、
            # 変換の意図がある場合は file_format の明示を必須にする
            suffix_format = _SUFFIX_TO_FORMAT.get(save_path.suffix.lower())
            if suffix_format is not None and suffix_format != file_format:
                raise ExcelError(
                    f"保存先の拡張子（{save_path.suffix}）が元ファイルの形式と一致しません。\n"
                    "形式を変換して保存する場合は file_format 引数で FileFormat 定数を"
                    "指定してください。（例: file_format=FileFormat.CSV）"
                )
        if is_dry_run():
            # パスワードは秘匿値なのでログには出さない（save_path のみ）
            dry_run_log("Excel を別名保存: %s", save_path)
            return
        # NOTE: FileFormat を省略して SaveAs すると Password / WriteResPassword が
        # 反映されないことがあるため、必ず明示して渡す
        self._wb.SaveAs(
            str(save_path),
            FileFormat=file_format,
            Password=read_pw,
            WriteResPassword=write_pw,
        )

    @measure
    def close(self) -> None:
        """Excel を閉じる。with 文を使う場合は自動で呼ばれる。

        Close が失敗しても Quit は必ず実行する（Excel プロセスを残さないため）。
        2回呼んでも安全。
        """
        try:
            if self._wb:
                self._wb.Close(SaveChanges=False)
        finally:
            self._wb = None
            excel = self._excel
            self._excel = None
            try:
                if excel:
                    excel.Quit()
            finally:
                # ローカルコピーは不要になったので消す。Excel がファイルロックを
                # 握っている間に消そうとすると Windows で失敗するため try で握る。
                self._cleanup_tmp()

    def _cleanup_tmp(self) -> None:
        """ローカルコピー（_tmp）を削除する（ライブラリ内部用）。

        2回呼ばれても安全。削除できた場合だけ _tmp を None に戻す。
        失敗時は次回の ``close()`` で再試行できるようパスを残すが、例外は上げない
        （Excel がファイルロックを握っているケースがあるため）。
        """
        tmp = self._tmp
        if tmp is None:
            return
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            logger.debug("一時ファイルを削除できませんでした: %s", tmp, exc_info=True)
        else:
            self._tmp = None


def _block_values(ws: Any, first_row: int, last_row: int, last_col: int) -> list[tuple[Any, ...]]:
    """シートの矩形範囲をまとめて読み、行ごとのタプルにして返す。

    セルを1つずつ読むと COM の往復が「行数 × 列数」になり、数万行では実用にならない。
    Range で一度に読めば往復は1回で済む。
    """
    if first_row > last_row or last_col < 1:
        return []
    values = ws.Range(ws.Cells(first_row, 1), ws.Cells(last_row, last_col)).Value
    # Range.Value は1セルだけの範囲でスカラーを返すため、行のタプルの形にそろえる。
    if not isinstance(values, tuple):
        return [(values,)]
    if not isinstance(values[0], tuple):
        return [values]
    return [tuple(row) for row in values]


def _range_values(
    ws: Any, first_row: int, first_col: int, last_row: int, last_col: int
) -> list[tuple[Any, ...]]:
    """指定した矩形だけを1回のCOM呼出しで読む。"""
    if first_row > last_row or first_col > last_col:
        return []
    values = ws.Range(ws.Cells(first_row, first_col), ws.Cells(last_row, last_col)).Value
    if not isinstance(values, tuple):
        return [(values,)]
    if values and not isinstance(values[0], tuple):
        return [values]
    return [tuple(row) for row in values]
