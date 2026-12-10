"""comken/toolbox/csv/file.py — CSV ファイルを1つのデータ領域として扱う。"""

from __future__ import annotations

import csv
import io
import logging
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import pandas as pd

from comken.core.encoding import CP932, UTF8, UTF8_SIG, normalize_encoding
from comken.core.files import atomic_write
from comken.core.files.ops import to_path
from comken.core.timer import measure
from comken.exceptions.files import (
    ComkenFileNotFoundError,
    CSVError,
    UnsupportedFileSuffixError,
)
from comken.exceptions.tables import InvalidTableInputError, TableError
from comken.runtime import is_dry_run

logger = logging.getLogger(__name__)

# 追記のとき、見出し行と文字コードを調べるために読むバイト数。全件は読まない
_APPEND_HEAD_BYTES = 64 * 1024


def _table_not_open_error(table_type: str) -> TableError:
    """``TableError`` の「with 文の外で表を操作した」文言。

    ``with`` の中で使うべきテーブルを、外で操作したときに使う。CSV は
    ``__enter__`` でファイルを開き、``__exit__`` で書き出すため、
    外で開くとファイルが閉じている。
    """
    return TableError(
        f"{table_type} は with 文の中で使ってください。"
        "\n対処: with 文の中で使う（CSV / Excel などは __enter__ で表を開く）。"
    )


def _read_only_write_error() -> TableError:
    """``TableError`` の「read_only のテーブルに書き込もうとした」文言。"""
    return TableError(
        "read_only=True のCSVには書き込めません。"
        "\n対処: 対象が読み取り専用でないか確認してください。"
        "書き込みたいときは read_only=True を外してください。"
    )


def _missing_header_message(path: Path) -> str:
    """``CSVError`` の「見出し行が無い」文言。"""
    return (
        f"CSV に見出し行がありません: {path}\n"
        "columns を指定するか、見出し行を追加してください。"
        "\n対処: 見出し行を追加するか、ヘッダーなし CSV なら columns を指定してください。"
    )


def _invalid_header_message(path: Path, reason: str) -> str:
    """``CSVError`` の「見出しに空欄・重複がある」文言。"""
    return (
        f"CSV の見出しが不正です: {path}\n{reason}"
        "\n対処: 1行目にある空欄・重複した見出しを直してください。"
        "新規 CSV に書き出すときは CSV(columns=[...]) で列を指定してください。"
    )


def _columns_required_message(path: Path) -> str:
    """``CSVError`` の「空 CSV に列を決定できない」文言。"""
    return (
        f"空の新規 CSV の列を決定できません: {path}\n"
        "CSV(columns=[...]) を指定してください。"
        "\n対処: 新規 CSV に書き出すときは CSV(columns=[...]) で列を指定してください。"
    )


def _row_length_error(path: Path, line_number: int, expected: int, actual: int) -> CSVError:
    """``CSVError`` の「データ行の列数が見出し数と一致しない」文言。"""
    return CSVError(
        f"CSV の{line_number}行目は列数が一致しません: {path}\n"
        f"見出しは{expected}列、データは{actual}列です。"
        "\n対処: 表示された行の区切り文字と値の数を確認してください。"
    )


def _encoding_detection_error(path: Path) -> CSVError:
    """``CSVError`` の「文字コードを判定できない」文言。"""
    return CSVError(
        "文字コードを判定できませんでした（UTF-8 / CP932 のどちらでも読めません）: "
        f"{path}\nencoding 引数で明示してください。"
        "\n対処: CSV の保存形式を確認し、管理者へ連絡してください。"
    )


def _inspect_csv_head(head: bytes) -> tuple[list[str], str, str] | None:
    """ファイルの先頭から ``(見出し, 文字コード, 改行)`` を読む。決められなければ ``None``。

    文字コードは、BOM 付きなら ``utf-8-sig``、見出しに ASCII 以外があれば ``utf-8`` →
    ``cp932`` の順。見出しが ASCII だけで BOM も無いものは、先頭だけでは決められないので ``None``
    （全件を書き直す経路は、こういうファイルを UTF-8 BOM 付きにそろえる約束がある）。
    """
    has_bom = head.startswith(b"\xef\xbb\xbf")
    body = head[3:] if has_bom else head
    newline_at = body.find(b"\n")
    if newline_at == -1:
        return None
    line = body[:newline_at]
    terminator = "\n"
    if line.endswith(b"\r"):
        line = line[:-1]
        terminator = "\r\n"
    if has_bom:
        encoding, text = UTF8_SIG, line.decode(UTF8, errors="replace")
    elif line.isascii():
        return None
    else:
        for candidate in (UTF8, CP932):
            try:
                text = line.decode(candidate)
            except UnicodeDecodeError:
                continue
            encoding = candidate
            break
        else:
            return None
    if text.count('"') % 2:
        return None
    parsed = list(csv.reader([text]))
    if len(parsed) != 1:
        return None
    return parsed[0], encoding, terminator


def _unencodable_error(
    path: Path, encoding: str, exc: UnicodeEncodeError
) -> InvalidTableInputError:
    """保った文字コードで表せない文字があるときのエラー（``?`` への暗黙の置換はしない）。"""
    offending = repr(exc.object[exc.start : exc.end])
    return InvalidTableInputError(
        f"CSV を {encoding} で書き込めません（保った文字コードで表せない文字があります）: "
        f"{path}\n"
        f"表せない文字: {offending}\n"
        "対処: ファイルを UTF-8 (BOM 付き) で保存し直すか、"
        "表せない文字を含む行を修正してください。"
    )


def _detect_csv_encoding(raw: bytes) -> str | None:
    """CSV バイト列の文字コードを推定する（読み込みと書き込みで共有）。

    戻り値:

    - ``utf-8-sig``: 先頭が UTF-8 BOM
    - ``utf-8``: BOM が無く、非 ASCII を含み UTF-8 として読める
    - ``cp932``: 上記以外で CP932 として読める
    - ``None``: 空 / 全部 ASCII（BOM なし）/ どちらも読めない

    読み込み時は ``utf-8-sig`` codec を使い（``utf-8`` 判定の場合も
    BOM の有無を codec が吸収する）、書き込み時は BOM の有無を保ったまま
    codec を選ぶ。``None`` の場合は読み込み・書き込みとも既定の
    ``utf-8-sig`` にフォールバックする。

    ``read_text()``（読み込み）と ``CSV`` の書き込み（``_write_encoding``）で同じ判定を
    共有する（プログラムが書く分は UTF-8 BOM 付きだが、人が Excel で開いて保存し直すと
    CP932 へ化けることがあるため、読みと書きで規則が食い違わないようにする）。
    """
    if not raw:
        return None
    if raw.startswith(b"\xef\xbb\xbf"):
        return UTF8_SIG
    # ASCII だけなら UTF-8 / CP932 どちらも復号でき、区別できない。
    # 呼び出し側で新規ファイルと同じ既定（``utf-8-sig``）を選んでもらう。
    if not any(byte > 0x7F for byte in raw):
        return None
    try:
        raw.decode(UTF8)
        return UTF8
    except UnicodeDecodeError:
        pass
    try:
        raw.decode(CP932)
        return CP932
    except UnicodeDecodeError:
        return None


def read_text(path: str | Path, *, encoding: str | None = None) -> str:
    """CSV ファイルをバイト列として読み、文字コードを判定して文字列を返す。

    文字コードは次の順で試す:

    1. ``encoding`` が ``None`` 以外なら、それをそのまま使う
       （`csv.reader` 側にも渡す想定なので、Python の codec 名を入れる。
       ``normalize_encoding`` で表記ゆれを吸収してから復号する）
    2. ``None``（既定）のときは ``_detect_csv_encoding`` で判定する:
       - ``utf-8-sig`` / ``utf-8`` の判定 → ``utf-8-sig`` codec で復号する
         （``utf-8-sig`` は BOM の有無を codec が吸収する）
       - ``cp932`` の判定 → ``cp932`` codec で復号する
       - 判定不能（空 / 全部 ASCII / どちらも読めない）→
         従来どおり ``utf-8-sig`` → ``cp932`` の順で
         ``UnicodeDecodeError`` をベースに再試行する

    ``None`` でどちらも読めなければ ``CSVError`` を投げる。
    ファイルの存在チェック・空ファイル分岐・BOM 除去などは呼び出し側に
    任せる（``CSV.read()`` では BOM 除去も含めて ``csv.reader`` が処理する）。

    ``CSV`` の読み込みと書き込み（``_write_encoding``）で同じ判定（``_detect_csv_encoding``）を
    共有する（プログラムが書く分は UTF-8 BOM 付きだが、人が Excel で開いて保存し直すと
    CP932 へ化けることがあるため、書き込みでも既存ファイルの文字コードを保つ）。
    """
    path = Path(path)
    raw = path.read_bytes()
    if encoding is not None:
        normalized = normalize_encoding(encoding)
        logger.debug("CSV 読み込み: %s, encoding=%s", path, normalized)
        try:
            return raw.decode(normalized)
        except (LookupError, ValueError) as error:
            # ``normalize_encoding`` は ``ValueError`` を上げる。
            # それ以外の codec 失敗（通常は UnicodeDecodeError）も同じ ``CSVError`` に
            # 揃えて、利用者へ対処法を伝える。
            raise CSVError(_invalid_encoding_message(path, encoding, error)) from error
    detected = _detect_csv_encoding(raw)
    if detected is None:
        # 判定不能（空 / 全部 ASCII）: 従来の utf-8-sig → cp932 の順で再試行する。
        # ASCII ファイルでは utf-8-sig が必ず成功する。
        candidates: tuple[str, ...] = (UTF8_SIG, CP932)
    elif detected == UTF8:
        # BOM なし UTF-8。``utf-8-sig`` codec なら BOM が無くても復号できる。
        candidates = (UTF8_SIG,)
    else:
        # ``utf-8-sig`` (BOM あり) / ``cp932`` の判定結果そのまま。
        candidates = (detected,)
    for candidate in candidates:
        try:
            decoded = raw.decode(candidate)
            logger.debug("CSV 読み込み: %s, encoding=%s (auto)", path, candidate)
            return decoded
        except UnicodeDecodeError:
            continue
    logger.debug("CSV 読み込み: 文字コードを判定できません: %s", path)
    raise _encoding_detection_error(path)


def _validate_columns(path: Path, columns: list[str]) -> None:
    """見出しが無い・空欄・重複を ``CSVError`` で止める（内部用）。"""
    if not columns:
        raise CSVError(_missing_header_message(path))
    empty = [index for index, column in enumerate(columns, 1) if column == ""]
    if empty:
        raise CSVError(_invalid_header_message(path, f"空の見出しがあります（{empty}列目）。"))
    duplicates = [column for column in dict.fromkeys(columns) if columns.count(column) > 1]
    if duplicates:
        raise CSVError(_invalid_header_message(path, f"重複する見出しがあります: {duplicates}"))


def _validated_rows(
    path: Path, text: str, columns: list[str] | None
) -> tuple[list[str], list[list[str]]]:
    """見出しと各行の列数を ``csv`` モジュールで確かめ、``(列名, データ行)`` を返す（内部用）。

    ``columns`` が ``None`` なら 1 行目を見出しにする。``pd.read_csv`` は重複した見出しを
    ``A.1`` と黙って直し、列が足りない行を NaN で埋めるため、読む前にここで止める。
    行番号は「ファイル上の行番号」（``reader.line_num``）で出す。空行を読み飛ばしても、
    利用者が見ている行とずれないようにするため。完全に空の行（ファイル末尾の余分な
    改行など）は ``pd.read_csv`` と同じく読み飛ばす（区切りのある行は空行ではない）。
    """
    reader = csv.reader(io.StringIO(text))
    rows: list[list[str]] = []
    for values in reader:
        if columns is None:
            columns = values
            _validate_columns(path, columns)
            continue
        if not values:
            continue
        if len(values) != len(columns):
            raise _row_length_error(path, reader.line_num, len(columns), len(values))
        rows.append(values)
    if columns is None:
        # UTF-8 BOM は文字ではなく署名なので、BOM だけのファイルにも見出しはない。
        raise CSVError(_missing_header_message(path))
    _validate_columns(path, columns)
    return columns, rows


def read_rows(path: str | Path) -> list[dict[str, str]]:
    """CSV を、値を文字列のまま ``{列名: 値}`` の行で返す（comken 内部用）。

    履歴 CSV のように comken 自身が書いて読む内部のファイルは、pandas に型を推測させず
    書いた文字列のまま扱いたいので、``CSV.read()`` ではなくこちらを使う。文字コードの
    自動判定と、見出し・列数の検査は ``CSV.read()`` と同じ。空のファイルは見出しが
    無いので ``CSVError``。公開 API（``csv/__init__.py`` の ``__all__``）には出さない。
    """
    path = Path(path)
    columns, rows = _validated_rows(path, read_text(path), None)
    return [dict(zip(columns, values, strict=True)) for values in rows]


def parse_text(text: str) -> list[list[str]]:
    """CSV 文字列を行ごとに ``list[str]`` へ分解する（comken 内部用）。

    公開 API（``csv/__init__.py`` の ``__all__``）には出さない。Bulk API 2.0 の
    結果 CSV を ``toolbox.salesforce`` から分解するためだけに置く。
    """
    return list(csv.reader(io.StringIO(text)))


def encode_rows_as_bytes(
    rows: list[dict[str, str]],
    *,
    write_bom: bool,
    write_header: bool,
) -> bytes:
    """``rows`` を ``csv`` モジュールの excel 方言（dialect）で ``\\r\\n`` 区切りに
    書き、バイト列で返す（comken 内部用）。

    ``CSV._write`` が ``csv.DictWriter`` で書く出力と同じバイト列になる
    ``csv`` モジュールの excel 方言（dialect）を使う。``atomic_write`` を通さない
    ので、``history.py`` のような「既存ファイルに末尾 1 行だけ足す」用途に
    使える。

    ``write_bom=True`` のときは先頭に BOM を付ける（新規ファイル用）、
    ``False`` のときは BOM を付けない（既存ファイルへの追記用）。
    ``write_header=True`` のときは ``csv.DictWriter.writeheader()`` の出力を
    先頭に書き足す（_新規ファイル_用）。既存ファイルへの追記では
    ``False`` を渡す（見出しは既にファイルにあるので二重に出力しない）。

    文字コードは UTF-8 系（``utf-8-sig`` / ``utf-8``）で、``CSV._write``
    の出力とバイト互換。

    公開 API には出さない（``csv/__init__.py`` の ``__all__`` に入れない）。
    """
    if not rows:
        return b""
    text_buf = io.StringIO(newline="")
    columns = list(rows[0].keys())
    writer = csv.DictWriter(text_buf, fieldnames=columns, extrasaction="raise")
    if write_header:
        writer.writeheader()
    writer.writerows(rows)
    text = text_buf.getvalue()
    if write_bom:
        return text.encode("utf-8-sig")
    return text.encode("utf-8")


def _invalid_encoding_message(path: Path, encoding: str, error: BaseException) -> str:
    """``CSVError`` の「指定された encoding が使えない」文言。"""
    return (
        f"CSV を指定された encoding で読み込めません: {path}\n"
        f"指定された encoding: {encoding!r}\n"
        f"詳細: {error}\n"
        "対処: encoding 引数を省略すると自動判定します。"
        "明示するときは主に cp932 / utf-8-sig / utf-8 を指定してください。"
    )


class CSV:
    """CSV ファイルを1つのデータ領域として、DataFrame で読み書きする。

    読むと ``pandas.DataFrame`` を返す。値の型は ``pd.read_csv`` と同じく pandas が推測し、
    空のセルは NaN になる。先頭のゼロを残したい列などは ``dtype=``（``pd.read_csv`` と同じ
    指定）で文字列にする。ヘッダーのないファイルは ``columns`` で列名を指定する。

    ``pd.read_csv`` を直接使わずにこのクラスを通す理由は、pandas に無い次の補正のため:

    - 文字コードの自動判定（下記）
    - 見出しの空欄・重複を止める（``pd.read_csv`` は重複した見出しを ``A.1`` と黙って直す）
    - 列数が見出しと合わない行を、ファイル上の行番号つきで止める
    - 書き込みを ``with`` の正常終了まで保留し、一時ファイル経由で置き換える。dry-run では書かない

    文字コード:

    - 読み込み時（``encoding=`` を ``None`` にした既定）は
      ``UTF-8 BOM 付き → BOM なし UTF-8 → CP932`` の順で自動判定する。
      詳細は ``read_text`` を参照。
    - 書き込み時は ``encoding=`` を明示すればその codec をそのまま使う。
      明示しない ``None`` のときは、**既存ファイルの文字コードを保つ**
      （BOM 付き UTF-8 は BOM 付きのまま、BOM なし UTF-8 は BOM なしのまま、
      CP932 は CP932 のまま）。新規ファイルや中身が空のファイル、
      ASCII だけで判定できないファイルは ``UTF-8 BOM 付き`` を既定にする。
    - 保った文字コードでは表せない文字を書き込もうとすると、
      ``?`` に置換せず ``InvalidTableInputError`` で停止する。
      このとき一時ファイルは ``atomic_write`` が片付けるため、
      元のファイルは無傷で残る。
    """

    def __init__(
        self,
        source: str | Path,
        *,
        encoding: str | None = None,
        columns: list[str] | None = None,
        dtype: Any = None,
        read_only: bool = False,
        dry_run: bool = False,
    ) -> None:
        self.path = to_path(source)
        if self.path.suffix.lower() != ".csv":
            raise UnsupportedFileSuffixError(self.path, (".csv",))
        # ``None`` は「自動判定」、それ以外は表記ゆれを codec 名へそろえてから保持する。
        # 無効な名前はここで ``CSVError`` に揃えて、利用者へ対処法を一緒に伝える。
        if encoding is None:
            self._encoding: str | None = None
        else:
            try:
                self._encoding = normalize_encoding(encoding)
            except ValueError as error:
                raise CSVError(_invalid_encoding_message(self.path, encoding, error)) from error
        self._columns = list(columns) if columns is not None else None
        self._dtype = dtype
        self._read_only = read_only
        self._dry_run = dry_run
        self._pending: pd.DataFrame | None = None
        # 既存ファイルへ「行を足すだけ」のときの保留。ファイルの中身は読まず、足す行だけを
        # 持つ（確定時にファイルの末尾へ書き足す）。``_plan_in_place_append`` が参照
        self._appended: pd.DataFrame | None = None
        # 末尾へ書き足すときの (文字コード, 改行) 。``_appended`` と同時に入る
        self._append_plan: tuple[str, str] | None = None
        # ``with`` の中だけで操作させるため、開いたかどうかを追跡する。
        self._is_open = False

    def __enter__(self) -> Self:
        self._is_open = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is None and not (self._read_only or self._dry_run or is_dry_run()):
            if self._appended is not None:
                logger.debug("CSV withブロック終了時に追記分を書き足し: %s", self.path)
                self._flush_appended()
            elif self._pending is not None:
                logger.debug("CSV withブロック終了時に保留内容を書き出し: %s", self.path)
                self._write(self._pending)
        self._is_open = False

    def _ensure_open(self) -> None:
        if not self._is_open:
            raise _table_not_open_error("CSV")

    @measure
    def read(self) -> pd.DataFrame:
        """全行を読み、DataFrame で返す（index は 0 始まりの連番）。

        ``replace()`` / ``append()`` で保留中の内容があれば、保存前でもそれを返す。
        保存してから読み直したときと同じ型になるよう、保留中の内容も CSV の文字列を
        経由して読み直す（書き換えても保留中の内容は変わらない）。
        """
        self._ensure_open()
        self._materialize_appended()
        if self._pending is not None:
            # replace/append の結果は保存前でも、同じ処理中の「今の表」として読める。
            logger.debug("CSV read は保留中の表を返します: %s", self.path)
            columns = [str(column) for column in self._pending.columns]
            if len(self._pending) == 0:
                return pd.DataFrame(columns=columns)
            return self._parse(self._pending.to_csv(index=False, header=False), columns)
        logger.debug("CSV 読み込み開始: %s", self.path)
        text = self._file_text()
        if text is None:
            return pd.DataFrame(columns=self._columns)
        columns, rows = _validated_rows(self.path, text, self._columns)
        frame = self._parse(text, self._columns) if rows else pd.DataFrame(columns=columns)
        logger.debug(
            "CSV 読み込み完了: %s, %d 行, %d 列",
            self.path,
            len(frame),
            len(columns),
        )
        return frame

    def _parse(self, text: str, columns: list[str] | None) -> pd.DataFrame:
        """検査済みの CSV 文字列を ``pd.read_csv`` で読む（内部用）。

        ``columns`` を渡すと見出しの無い文字列として読み、その列名を付ける。
        """
        return pd.read_csv(
            io.StringIO(text),
            header=None if columns is not None else 0,
            names=columns,
            dtype=self._dtype,
        )

    def _file_text(self) -> str | None:
        """ファイルを文字列で読む。空のファイルで ``columns=`` があれば ``None``（内部用）。"""
        if not self.path.exists():
            logger.debug("CSV ファイルが存在しません: %s", self.path)
            raise ComkenFileNotFoundError("CSV ファイル", self.path)
        if self.path.stat().st_size == 0:
            logger.debug("CSV は空ファイルです: %s", self.path)
            if self._columns is None:
                raise CSVError(_missing_header_message(self.path))
            return None
        return self._read_text()

    def _read_raw(self) -> pd.DataFrame:
        """ファイルの中身を、値を文字列のまま DataFrame にする（追記の内部用）。

        追記で全件を書き直すとき、既存の行を ``read()`` で読むと pandas の型の推測で
        ``"0001"`` が ``1`` に、``"1.50"`` が ``1.5`` に変わって書き戻されてしまう。
        既存の行はファイルにある文字列のまま書き戻すため、こちらで読む。
        """
        text = self._file_text()
        if text is None:
            return pd.DataFrame(columns=self._columns)
        columns, rows = _validated_rows(self.path, text, self._columns)
        return pd.DataFrame(rows, columns=columns, dtype=object)

    def _read_text(self) -> str:
        # 汎用ヘルパーに判定を委譲する（履歴CSVなどからも同じロジックを使う）
        return read_text(self.path, encoding=self._encoding)

    def replace(self, frame: pd.DataFrame) -> None:
        """ファイルの中身を ``frame`` で全置換する。確定は ``save()`` か ``with`` の正常終了。

        列の無い DataFrame（``pd.DataFrame()``）を渡すと、今の列のまま行を 0 件にする。
        列は ``columns=``、保留中の内容、既存ファイルの見出しの順に探す。
        """
        self._ensure_open()
        if self._read_only:
            raise _read_only_write_error()
        frame = _require_frame(frame, "置換")
        self._materialize_appended()
        if len(frame.columns) == 0:
            columns = self._columns
            if columns is None and self._pending is not None:
                columns = list(self._pending.columns)
            if columns is None and self.path.exists() and self.path.stat().st_size > 0:
                columns = list(self.read().columns)
            if columns is None:
                raise CSVError(_columns_required_message(self.path))
            frame = pd.DataFrame(columns=columns)
        else:
            _check_column_names(frame)
        self._pending = frame.reset_index(drop=True)
        logger.debug(
            "CSV replace を保留: %s, %d 行, %d 列",
            self.path,
            len(frame),
            len(frame.columns),
        )
        # replace は計画を作るだけにする。途中で例外が起きたときに、
        # それまでの一部だけがファイルへ残ると復旧しにくいためである。

    def append(self, frame: pd.DataFrame) -> None:
        """行を保留して追加する。確定は ``save()`` か ``with`` の正常終了で行う。

        ``frame`` の列は、ファイル（または保留中の内容）と同じ列名でなければならない
        （並び順は問わず、ファイルの並びにそろえる）。違えば ``TableError`` で止める。

        既存ファイルの文字コードが見出しから決まるとき（BOM 付き UTF-8、見出しに日本語が
        ある UTF-8 / CP932）で、``columns=`` と ``dtype=`` を指定していないときは、
        **ファイルの中身を読まず**、確定のときに末尾へ書き足す（行数によらず一定の時間）。
        それ以外は、全件を読んで書き直す。追記のあとに ``read()`` などを
        呼ぶと、そこで初めてファイルを読む。
        """
        self._ensure_open()
        if self._read_only:
            raise _read_only_write_error()
        frame = _require_frame(frame, "追記")
        if self._appended is not None:
            self._appended = _concat_same_columns(self._appended, frame)
            logger.debug("CSV append を保留（末尾へ書き足し）: %s, +%d 行", self.path, len(frame))
            return
        plan = self._plan_in_place_append()
        if plan is not None:
            # ファイルの中身は読まない。足す行だけを持っておき、確定のときに末尾へ書き足す
            columns, encoding, terminator = plan
            self._appended = _concat_same_columns(pd.DataFrame(columns=columns), frame)
            self._append_plan = (encoding, terminator)
            logger.debug("CSV append を保留（末尾へ書き足し）: %s, +%d 行", self.path, len(frame))
            return
        if self._pending is not None:
            current = self._pending
        elif self.path.exists():
            current = self._read_raw()
        elif self._columns is not None:
            current = pd.DataFrame(columns=self._columns)
        else:
            raise ComkenFileNotFoundError("CSV ファイル", self.path)
        self._pending = _concat_same_columns(current, frame)
        logger.debug(
            "CSV append を保留: %s, +%d 行 (合計 %d 行)",
            self.path,
            len(frame),
            len(self._pending),
        )

    @measure
    def save(self) -> None:
        """保留中の内容を CSV ファイルへ保存する。

        長い処理の途中で確定したいときに使う。``with`` を分けて閉じ開きすると、
        共有サーバー上のファイルではロックや同期の問題を自分で作り出すことになるため、
        この経路を残している。``save()`` の後は ``_pending = None`` を立て、
        ``with`` 終了時にもう一度書き込まないようにしている。
        """
        self._ensure_open()
        # replace はメモリ上で準備し、save または正常終了した with でだけファイルへ反映する。
        if self._read_only or self._dry_run or is_dry_run():
            return
        if self._appended is not None:
            self._flush_appended()
        elif self._pending is not None:
            self._write(self._pending)
            self._pending = None

    def _plan_in_place_append(self) -> tuple[list[str], str, str] | None:
        """既存ファイルの末尾へ、行を足すだけで済むかを調べる（内部用）。

        足せるときは ``(列名, 書き足す文字コード, 改行)`` を返す。足せないとき
        （全件を読んで書き直す）は ``None``。**ファイルの先頭だけを読み**、
        全件は読まない。次のどれかに当たるときは ``None``:

        - すでに保留中の内容がある、``columns=`` や ``dtype=`` を指定している
          （見出しの無いファイル・型の指定は、全件を書き直す経路が担当する）
        - ファイルが無い・空・先頭 64 KiB に見出し行の終わりが無い・見出しの引用符が閉じていない
        - 文字コードが先頭だけでは決められない（見出しが ASCII だけで BOM も無い。全件を書き直す
          経路は、こういうファイルを UTF-8 BOM 付きにそろえる約束がある）、または ``encoding=`` の
          明示がファイルの文字コードと違う（変換して書き直す必要がある）
        """
        if self._pending is not None or self._columns is not None or self._dtype is not None:
            return None
        try:
            if not self.path.is_file() or self.path.stat().st_size == 0:
                return None
            with self.path.open("rb") as binary:
                head = binary.read(_APPEND_HEAD_BYTES)
        except OSError:
            return None
        inspected = _inspect_csv_head(head)
        if inspected is None:
            return None
        columns, header_encoding, terminator = inspected
        _validate_columns(self.path, columns)
        if self._encoding is not None and self._encoding != header_encoding:
            # 明示した文字コードがファイルのものと違えば、変換して全件を書き直す経路へ
            return None
        # BOM はファイルの先頭にだけあればよい。書き足す分には付けない
        return columns, (UTF8 if header_encoding == UTF8_SIG else header_encoding), terminator

    def _flush_appended(self) -> None:
        """``_plan_in_place_append`` で保留した行を、ファイルの末尾へ書き足す（内部用）。"""
        frame, plan = self._appended, self._append_plan
        self._appended = None
        self._append_plan = None
        if frame is None or plan is None or len(frame) == 0:
            return
        encoding, terminator = plan
        text = frame.to_csv(index=False, header=False, lineterminator=terminator)
        try:
            payload = text.encode(encoding)
        except UnicodeEncodeError as exc:
            raise _unencodable_error(self.path, encoding, exc) from exc
        logger.debug("CSV 書き足し: %s, +%d 行, encoding=%s", self.path, len(frame), encoding)
        with self.path.open("r+b") as binary:
            binary.seek(0, io.SEEK_END)
            if binary.tell() > 0:
                # 前回の書き込みが途中で切れて末尾が改行で終わっていないときは、
                # 改行を足してから書く
                binary.seek(-1, io.SEEK_END)
                if binary.read(1) != b"\n":
                    binary.write(terminator.encode("ascii"))
            binary.write(payload)

    def _materialize_appended(self) -> None:
        """保留した「足すだけの行」を、全件の表（``_pending``）に展開する（内部用）。

        追記のあとに ``read()`` / ``replace()`` が呼ばれたとき、
        「ファイルの中身 + 足した行」を返す必要があるので、そこで初めてファイルを読む。
        """
        if self._appended is None:
            return
        additions = self._appended
        self._appended = None
        self._append_plan = None
        self._pending = _concat_same_columns(self._read_raw(), additions)

    def _write(self, frame: pd.DataFrame) -> None:
        encoding = self._write_encoding
        logger.debug(
            "CSV 書き込み: %s, %d 行, %d 列, encoding=%s",
            self.path,
            len(frame),
            len(frame.columns),
            encoding,
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # ``csv`` モジュールの既定（excel 方言）と同じ ``\r\n`` 区切りで書く。NaN は空欄になる
        text = frame.to_csv(index=False, lineterminator="\r\n") if len(frame.columns) else ""
        try:
            payload = text.encode(encoding)
        except UnicodeEncodeError as exc:
            # 保った文字コード（``encoding``）で表せない文字が含まれている。
            # 書き始める前に止めるので、元のファイルは無傷で残る。``?`` への暗黙の置換はしない。
            raise _unencodable_error(self.path, encoding, exc) from exc
        with atomic_write(self.path) as temporary_path:
            temporary_path.write_bytes(payload)

    @property
    def _write_encoding(self) -> str:
        """書き込む codec を返す。

        - ``encoding=`` を明示したときはその値をそのまま使う（読み込みと同じ指定）。
        - ``encoding=None`` のとき、書き込み先が既存ファイルなら
          ``_detect_csv_encoding`` で文字コードを判定して保ったまま書き込む
          （UTF-8 BOM 付き → BOM 付き UTF-8、BOM なし UTF-8 → BOM なし UTF-8、
          CP932 → CP932）。新規ファイルや中身が無いファイル、
          ASCII だけで判定できないファイルは ``UTF-8 BOM 付き`` を既定にする。

        ``encoding`` を明示した ``CSV`` でも、保った codec と同じ理由で表せない
        文字を書き込もうとすると ``_write`` が ``InvalidTableInputError``
        を投げる（黙って ``?`` に置換しない）。
        """
        if self._encoding is not None:
            return self._encoding
        if not self.path.exists() or self.path.stat().st_size == 0:
            # 既存ファイルが無い、または中身が無い。判定しようがないので
            # 新規ファイルと同じ既定（``utf-8-sig``）にする。
            return UTF8_SIG
        detected = _detect_csv_encoding(self.path.read_bytes())
        # 判定不能（全部 ASCII / どちらも読めない）は既定の ``utf-8-sig`` に
        # フォールバックする。
        return detected if detected is not None else UTF8_SIG

    def count(self) -> int:
        """データ行数を返す。"""
        self._ensure_open()
        return len(self.read())


def _require_frame(frame: object, action: str) -> pd.DataFrame:
    """書き込む値が DataFrame であることを確かめる（``replace`` / ``append`` の内部用）。"""
    if not isinstance(frame, pd.DataFrame):
        raise InvalidTableInputError(
            f"CSV の{action}には pandas の DataFrame を指定してください"
            f"（渡された値: {type(frame).__name__}）。"
            "\n対処: 行のリストは pd.DataFrame(rows) で DataFrame にしてから渡してください。"
        )
    return frame


def _check_column_names(frame: pd.DataFrame) -> None:
    """書き込む DataFrame の列名に空欄・重複が無いことを確かめる（内部用）。

    書いたファイルを次に読むとき、見出しの検査で止まるのを書く時点で防ぐ。
    """
    columns = [str(column) for column in frame.columns]
    duplicates = [column for column in dict.fromkeys(columns) if columns.count(column) > 1]
    if "" in columns or duplicates:
        raise TableError(
            f"書き込む表の列名に空欄か重複があります: {columns}"
            "\n対処: DataFrame の列名を直してから書き込んでください。"
        )


def _concat_same_columns(current: pd.DataFrame, additions: pd.DataFrame) -> pd.DataFrame:
    """``current`` の末尾に ``additions`` を足す。列名がそろっていなければ止める（内部用）。

    ``pd.concat`` は列が違っても NaN で埋めて黙ってつなぐので、CSV に列のずれた行が
    書かれないよう、ここで止める。並び順だけの違いは ``current`` の並びにそろえる。
    """
    if set(current.columns) != set(additions.columns) or len(additions.columns) != len(
        current.columns
    ):
        raise TableError(
            f"追記する行の列が、CSV の列と一致しません。\n"
            f"CSV の列: {list(current.columns)}\n追記する列: {list(additions.columns)}"
            "\n対処: 追記する DataFrame の列名を CSV の見出しにそろえてください。"
        )
    ordered = additions.reindex(columns=current.columns)
    if len(current) == 0:
        return ordered.reset_index(drop=True)
    return pd.concat([current, ordered], ignore_index=True)
