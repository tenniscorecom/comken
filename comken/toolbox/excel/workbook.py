"""comken/toolbox/excel/workbook.py — Excel ブックとデータ領域を操作する。"""

# Sheet / ExcelCOMHandler は TYPE_CHECKING 内だけで import して注釈に使うため、評価を遅延する。
from __future__ import annotations

import hashlib
import logging
import shutil
import warnings
from collections.abc import Iterator
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal, Self, cast
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.drawing import image as openpyxl_image
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from comken.core.files import atomic_write
from comken.core.files.atomic import clear_read_only
from comken.core.files.ops import (
    copy_to_local_if_large,
    new_excel_working_copy_path,
    remove_local_copy,
    to_path,
)
from comken.core.table.model import Table
from comken.core.timer import measure
from comken.core.types import Row, TypeMap
from comken.exceptions import (
    ComkenFileNotFoundError,
    ExcelError,
    SheetNotFoundError,
    TableError,
    UnsupportedFileSuffixError,
)
from comken.runtime import dry_run_log, is_dry_run
from comken.toolbox.excel.computed import ComputedValueReader, load_workbook_or_explain
from comken.toolbox.excel.sheet import Sheet, iter_rows_requires_read_only_error
from comken.toolbox.excel.table import ExcelTable, add_table_definition, table_from_rows
from comken.toolbox.excel.table_validation import validate_range_for_table

if TYPE_CHECKING:
    from comken.toolbox.windows.excel_com import ExcelCOMHandler

Engine = Literal["openpyxl", "com"]

_EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xltx", ".xltm"}

logger = logging.getLogger(__name__)


def _engine_not_supported_error(operation: str) -> TableError:
    """``TableError`` の「engine='com' で openpyxl 専用 API を呼んだ」文言。"""
    return TableError(
        f"engine='com' では excel.{operation}() は使えません。"
        "Sheet 系の API と書き込みは openpyxl 経路で開いてください。"
        "\n対処: Excel(path) のように engine を指定せずに開いてください"
        "（読むだけなら engine='com' でも excel.read_table() / excel.read() が使えます）。"
    )


def _engine_openpyxl_only_error(operation: str) -> TableError:
    """``TableError`` の「engine='openpyxl' で COM 専用 API を呼んだ」文言。"""
    return TableError(
        f"engine='openpyxl' では excel.{operation}() は使えません。"
        f"engine='com' で開いた Excel インスタンス、または "
        f"excel.com_handler.{operation}() を使ってください。"
        "\n対処: Excel(path, engine='com') で開いてください。"
    )


def _table_not_open_error(table_type: str) -> TableError:
    """``TableError`` の「with 文の外で表を操作した」文言。"""
    return TableError(
        f"{table_type} は with 文の中で使ってください。"
        "\n対処: with 文の中で使う（CSV / Excel などは __enter__ で表を開く）。"
    )


# openpyxl が読み書きしないため、openpyxl で保存すると消える部品。
# キーはブック（zip）の中のパスの先頭、値は利用者に見せる名前。
_PARTS_LOST_BY_OPENPYXL = {
    "xl/connections.xml": "Power Query・外部データの接続",
    "xl/queryTables/": "Power Query・外部データの接続",
    "xl/slicers/": "スライサー",
    "xl/slicerCaches/": "スライサー",
    "xl/timelines/": "タイムライン",
    "xl/ctrlProps/": "フォームコントロール（ボタン・チェックボックスなど）",
    "xl/activeX/": "ActiveX コントロール",
}

# 図描画の中の図形・テキストボックス・グループ・コネクタ。openpyxl はグラフと画像しか読まない。
_SHAPE_TAGS = (b"<xdr:sp>", b"<xdr:sp ", b"<xdr:grpSp>", b"<xdr:cxnSp>", b"<xdr:cxnSp ")


def _parts_lost_by_openpyxl(path: Path) -> list[str]:
    """openpyxl で保存すると消えるものが ``path`` のブックにあれば、その名前を返す。"""
    if not path.exists():
        return []
    lost: set[str] = set()
    with ZipFile(path) as archive:
        for name in archive.namelist():
            for prefix, label in _PARTS_LOST_BY_OPENPYXL.items():
                if name.startswith(prefix):
                    lost.add(label)
            if name.startswith("xl/drawings/drawing") and name.endswith(".xml"):
                drawing = archive.read(name)
                if any(tag in drawing for tag in _SHAPE_TAGS):
                    lost.add("図形・テキストボックス")
            # openpyxl は Pillow が無いと画像を読み飛ばす
            if name.startswith("xl/media/") and openpyxl_image.PILImage is None:
                lost.add("画像（Pillow が入っていないため）")
    return sorted(lost)


# Excel がシート名に使えない文字と、長さの上限
_SHEET_NAME_FORBIDDEN = set("\\/?*[]:")
_SHEET_NAME_MAX = 31


def _check_sheet_name(name: str) -> None:
    """Excel が受け付けないシート名なら ``ExcelError`` で止める。

    使えない文字は openpyxl が英語の ``ValueError`` で止め、31 文字を超える名前は
    警告だけで保存してしまう（Excel で開くと修復を求められる）ため、ここで先に確かめる。
    """
    bad = sorted({char for char in name if char in _SHEET_NAME_FORBIDDEN})
    if bad:
        raise ExcelError(
            f"シート名に使えない文字があります: {name}（{' '.join(bad)}）\n"
            "対処: \\ / ? * [ ] : を含まない名前にしてください（全角に置き換えるなど）。"
        )
    if len(name) > _SHEET_NAME_MAX:
        raise ExcelError(
            f"シート名が {len(name)} 文字あります（Excel は {_SHEET_NAME_MAX} 文字まで）: {name}\n"
            f"対処: {_SHEET_NAME_MAX} 文字以内の名前にしてください。"
        )


def _force_local_copy(path: Path) -> tuple[Path, Path]:
    """UNCパス上のブックを作業コピーへ複製し、``(working_path, tmp_path)`` を返す。

    ``copy_to_local_if_large`` はサイズでコピーを判定するが、UNCパス指定時
    （書き込み経路）はサイズに関わらず作業コピーを使うのが要件。保存時に
    元へ書き戻す関係上、tmp のライフサイクルは呼び出し側が持つ。
    """
    tmp_path = new_excel_working_copy_path(path.suffix)
    shutil.copy2(path, tmp_path)
    clear_read_only(tmp_path)  # 元が読み取り専用だと、コピーも消せなくなる
    logger.debug("作業コピーを作成しました: src=%s tmp=%s", path, tmp_path)
    return tmp_path, tmp_path


class Excel:
    """Excel ワークブックを開き、シート単位の操作を提供する。"""

    PY_PREFIX = "PY_"

    def __init__(
        self,
        source: str | Path,
        *,
        types: TypeMap | None = None,
        read_only: bool = False,
        local_copy: bool | None = None,
        engine: Engine = "openpyxl",
    ) -> None:
        """設定を保持する。**ブックは開かない**。

        ``with`` の中で ``__enter__`` が呼ばれたとき、はじめてブックを開く。
        読み取り専用で開くか、書き込み用に開くかは引数 ``read_only`` で
        切り替える。利用者がエンジンを選ぶ必要はない。通常操作はOpenPyXLを使い、
        未計算の数式値の読取りとVBA実行だけ、一時的にExcel COMへ昇格する。
        ``local_copy=None`` の既定では、書き込み時にUNCパスのブックだけ
        一時作業コピーを使う（読み取り専用では UNC でもコピーしない。保存が無いため
        「作業中だけローカルを使い、保存時に元へ戻す」契約を適用する場面がない）。
        ``local_copy=True`` で強制、``local_copy=False`` で無効化でき、保存先は常に
        元ファイルになる。

        ``engine`` でブックを開く実装を選べる。``"openpyxl"``（既定）は openpyxl を
        使う通常経路、``"com"`` は pywin32 経由で Excel COM に接続する。
        ``"com"`` は約31シート+ピボット十数個のような openpyxl で重いブック、
        または数式・マクロ・COM 固有 API を直接利用したいときに使う。
        ``local_copy`` の扱いはエンジンごとに分かれる（``engine='com'`` のときは
        ``ExcelCOMHandler`` の ``local_copy_threshold_mb`` に変換する。未指定なら
        ``__enter__`` で一度だけ警告する）。

        ``read_only``、dry-run、またはwithブロックが例外で終わった場合は保存しない。
        """
        self.path = to_path(source)
        if self.path.suffix.casefold() not in _EXCEL_SUFFIXES:
            raise UnsupportedFileSuffixError(self.path, tuple(sorted(_EXCEL_SUFFIXES)))
        self._types = dict(types or {})
        self._read_only = read_only
        self._engine = engine
        # ``_local_copy_required`` は「作業コピーが必要か」を bool で持つ openpyxl 側の内部表現。
        # engine='com' の経路では openpyxl を使わないのでこの値は参照しない。
        # ``_local_copy`` は呼び出し時の ``local_copy`` の値を ``bool | None`` でそのまま残し、
        # engine='com' 経路で「ユーザーが明示したか」を警告判定に使う。
        self._local_copy: bool | None = local_copy
        if local_copy is None:
            # 読み取り専用は保存が無いため作業コピー（=後で元へ書き戻す中間ファイル）が
            # 要らない。UNC でもネットワーク越しに直接読む（openpyxl の read_only
            # ストリームはUNC でも安定して動作する）。
            if read_only:
                self._local_copy_required = False
            else:
                # 書き込み時は UNC でのみ作業コピーを挟む。ローカルドライブは
                # そもそもネットワーク問題の起きない素の読み書きで十分。
                self._local_copy_required = self._is_unc_path(self.path)
        else:
            self._local_copy_required = local_copy
        logger.debug(
            "Excel を初期化しました: path=%s engine=%s read_only=%s local_copy=%s "
            "local_copy_required=%s",
            self.path,
            self._engine,
            self._read_only,
            self._local_copy,
            self._local_copy_required,
        )
        self._local_copy_path: Path | None = None
        self._working_path: Path = self.path
        self._working_copy_is_stale = False
        # 通常 Workbook は遅延。read_only で stream だけで完結する経路
        # (``_read_computed_rows``) では開かれない。書き込みや Excel テーブル API
        # が要求されたときだけ遅延オープンする。
        self._workbook: Workbook | None = None
        # 数式判定用の read_only ストリーム Workbook。``_read_computed_rows`` 系の
        # ホットパスから zip を 1 度しか読まないようキャッシュする。
        self._stream_workbook: Workbook | None = None
        self._stream_workbook_data_only: Workbook | None = None
        # engine='com' 用に保持する ExcelCOMHandler。openpyxl 経路では触らない。
        self._com_handler: ExcelCOMHandler | None = None
        # engine='com' で local_copy 未指定の警告を ``__enter__`` で1度だけ出す。
        self._local_copy_warned = False
        self._is_open = False
        self._is_closed = False
        self._is_dirty = False
        # 数式計算結果の読み取りは別クラスへ委譲する（``workbook.py`` を
        # 肥大化させないため、``ComputedValueReader`` が ``Excel`` を参照する）。
        self._computed = ComputedValueReader(self)

    def __enter__(self) -> Self:
        # 既に開いている状態で再度入ってきた場合は、二重にブックを開かない。
        if self._is_open and not self._is_closed:
            logger.debug("Excel は既に開いています: %s", self.path)
            return self
        logger.debug("Excel を開きます: path=%s engine=%s", self.path, self._engine)
        if self._engine == "com":
            self._enter_com_engine()
            return self
        self._enter_openpyxl_engine()
        return self

    def _enter_com_engine(self) -> None:
        """``engine='com'`` でブックを開く（``__enter__`` の一部）。"""
        # pywin32 が無い環境では ExcelCOMHandler を import できない。関数内 import に
        # することで openpyxl 経路だけを使う利用側-PC では import 失敗を避ける
        # （既存 ``_read_range_with_com`` と同じ設計）。
        from comken.toolbox.windows.excel_com import ExcelCOMHandler

        if not self._working_path.exists():
            # COM は既存ファイルを開くための経路なので、新規ファイル作成は openpyxl に任せる
            logger.debug("COM 用ブックが存在しません: %s", self.path)
            raise ComkenFileNotFoundError(
                "Excel ファイル",
                self.path,
                "パスが正しいか、ファイルが存在するかを確認してください。",
            )
        threshold = self._resolve_com_local_copy_threshold()
        self._com_handler = ExcelCOMHandler(self._working_path, local_copy_threshold_mb=threshold)
        self._is_open = True
        self._is_closed = False
        logger.debug(
            "COM ブックを開きました: working_path=%s threshold_mb=%s",
            self._working_path,
            threshold,
        )

    def _resolve_com_local_copy_threshold(self) -> float:
        """``engine='com'`` 用の ``local_copy_threshold_mb`` を ``_local_copy`` から算出する。"""
        if self._local_copy is True:
            # 強制コピー: ``copy_to_local_if_large`` は ``threshold_mb=0`` を「コピー無効」
            # と扱うため、別の特別値(負値)で「しきい値判定を必ずスキップする」を表す。
            # 公開APIは ``float`` のまま、Sheets 属性表現と整合させる。
            return -1
        if self._local_copy is False:
            # ``copy_to_local_if_large`` は ``threshold_mb=0`` を「コピー無効」と
            # 扱うので、``float('inf')`` を渡しても同じ結果になる（stat() 比較が
            # 常に True になり、元パスをそのまま返す）。
            return float("inf")
        if not self._local_copy_warned:
            warnings.warn(
                "engine='com' で local_copy を明示していません。"
                "UNC パスでは不安定になることがあるため、"
                "local_copy=True か local_copy=False を明示してください。",
                stacklevel=2,
            )
            self._local_copy_warned = True
            logger.debug(
                "engine='com' で local_copy 未指定の警告を1度だけ出しました: %s", self.path
            )
        return 10  # ExcelCOMHandler の既定

    def _enter_openpyxl_engine(self) -> None:
        """``engine='openpyxl'`` でブックを開く（``__enter__`` の一部）。"""
        self._resolve_openpyxl_working_path()
        self._open_openpyxl_workbook()
        self._is_open = True
        self._is_closed = False

    def _resolve_openpyxl_working_path(self) -> None:
        """``engine='openpyxl'`` 用の作業パスを決定し ``self._working_path`` を設定する。

        ``self._local_copy_required`` が真でファイルが存在するなら
        ``_force_local_copy()`` でローカル作業コピーを使い、そうでなければ
        ``self.path`` をそのまま使う。
        """
        if self._local_copy_required and self.path.exists():
            # NAS・ネットワークドライブ上のブックを直接扱うと OpenPyXL/Excel の I/O が
            # 不安定になることがある。作業中だけローカルを使い、保存時に元のパスへ戻す。
            # docs/ARCHITECTURE.md §6 では「大きなブック」と書かれているが、UNC ではサイズに関わら
            # ず全件コピーする（社内で扱うブックは小さく個別閾値を設ける実務的意義が薄い）。
            self._working_path, self._local_copy_path = _force_local_copy(self.path)
            logger.debug(
                "openpyxl ブックの作業コピーを使用します: src=%s working=%s",
                self.path,
                self._working_path,
            )
        else:
            self._working_path = self.path

    def _open_openpyxl_workbook(self) -> None:
        """``self._read_only`` に応じて openpyxl のブックを開く（``self._workbook`` を設定）。

        書き込み用は ``__enter__`` で必ず開く。読み取り専用は遅延オープンのままにし、
        ``_working_path`` が存在しなければ ``ComkenFileNotFoundError`` を送出する。
        """
        if not self._read_only:
            # 書き込み用ブックは __enter__ で必ず開く。``_read_computed_rows`` のように
            # メモリ上のセル値を参照する経路があるため。
            if self._working_path.exists():
                self._workbook = load_workbook_or_explain(self._working_path, self.path)
                logger.debug(
                    "openpyxl でブックを読み込みました: working_path=%s read_only=False",
                    self._working_path,
                )
            else:
                self._workbook = Workbook()
                logger.debug(
                    "openpyxl で新規ブックを作成しました: working_path=%s", self._working_path
                )
        else:
            # 読み取り専用では Workbook を遅延オープンする。``Sheet.table()`` や
            # ``excel.sheet(...)._worksheet[...]`` のように通常Worksheetを要求する
            # 経路は、その時点で ``_ensure_normal_workbook()`` が開く。
            if not self._working_path.exists():
                logger.debug("読み取り専用ブックが存在しません: %s", self.path)
                raise ComkenFileNotFoundError(
                    "Excel ファイル",
                    self.path,
                    "パスが正しいか、ファイルが存在するかを確認してください。",
                )
            logger.debug(
                "openpyxl 読み取り専用ブックは遅延オープンします: working_path=%s",
                self._working_path,
            )

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        # 例外時に保存すると、途中までの変更で元ファイルを壊す可能性がある。
        # read_only と dry-run の扱いは close() 側へ集約している。
        logger.debug(
            "Excel を閉じます: path=%s exc_type=%s save=%s",
            self.path,
            exc_type.__name__ if exc_type is not None else None,
            exc_type is None,
        )
        self.close(save=exc_type is None)

    def sheet(self, name: str | None = None) -> Sheet:
        """名前でシートを取得する。未存在の新規ブックでは最初のシートを改名する。

        ``PY_`` で始まるかどうかに関係なく、どのシートも同じように取れる。
        名前を省略できるのは、ブックにシートが 1 枚だけのとき。
        """
        # engine='com' は Worksheet を返さない設計（``Sheet`` 系 API は openpyxl 前提）。
        # 共通 API（``list_sheets`` / ``last_row`` / ``has_sheet`` など）か
        # ``excel.com_handler`` 経由で操作する。
        if self._engine == "com":
            self._ensure_open()
            raise _engine_not_supported_error("sheet")
        self._ensure_normal_workbook()
        assert self._workbook is not None
        if name is None:
            if len(self._workbook.sheetnames) != 1:
                raise SheetNotFoundError("省略", self._workbook.sheetnames)
            name = self._workbook.sheetnames[0]
            logger.debug("名前を省略したシートを 1 件に特定しました: %s", name)
        if name not in self._workbook.sheetnames:
            if not self.path.exists() and self._is_pristine_workbook():
                cast(Worksheet, self._workbook.active).title = name
                self._is_dirty = True
                logger.debug(
                    "新規ブックのアクティブシートを改名しました: name=%s path=%s",
                    name,
                    self.path,
                )
            else:
                raise SheetNotFoundError(name, self._workbook.sheetnames)
        return Sheet(self, self._workbook[name])

    def find_sheet(self, *candidates: str) -> str:
        """候補を順に試し、最初に見つかったシートの名前を返す。

        「古いファイルと新しいファイルでシート名が違う」「テンプレ更新で
        シート名が変わった」のように、**業務上よくある候補の違い**を 1 行で
        吸収する。 ``Config`` 側で ``SHEET_NAME = [Sheet1, 一覧]`` のように
        候補リストを持っておき、その順番に試したいときに使う。

        戻り値は **シート名（``str``）**。``Sheet`` インスタンスが要るときは
        戻ってきた名前を ``self.sheet(name)`` に渡す。

        候補が全て見つからないときは、最後の試行の名前で ``SheetNotFoundError``
        を送出する（メッセージにブックに実在するシート名一覧が入るので、
        利用者が config を直せる）。 候補を 1 つも渡さなかったときも、
        同じ例外（候補名が空文字・実在シート一覧入り）で止める。

        ``self.sheet(name)`` を経由せず ``sheetnames`` の所属判定で済ませる。
        ``sheet()`` は未存在の新規ブックで **自動でリネーム**する仕様なので、
        候補違いのときに知らぬ間にブックが変わる事故を防ぐ。
        """
        if self._engine == "com":
            self._ensure_open()
            raise _engine_not_supported_error("find_sheet")
        self._ensure_normal_workbook()
        assert self._workbook is not None
        last_error = SheetNotFoundError(
            "" if not candidates else candidates[-1], self._workbook.sheetnames
        )
        for name in candidates:
            if name in self._workbook.sheetnames:
                logger.debug("find_sheet がヒットしました: name=%s", name)
                return name
            logger.debug("find_sheet の候補にヒットしませんでした: name=%s", name)
            last_error = SheetNotFoundError(name, self._workbook.sheetnames)
        raise last_error

    def write(self, sheet_name: str, table_name: str, table: Table) -> None:
        """シートのテーブルへ表を書く。無ければ作り、あれば中身を全部置き換える。

        **同じコードを何回実行しても止まらない。** 1回目はシートと
        テーブルを新しく作り、2回目以降は既存テーブルの中身を全部置き換える
        （シート内の他のテーブルや書式はそのまま残る）。

        置き換えは ``ExcelTable.replace`` と同じ安全装置が効く。既存の見出しに
        無い列は ``ExcelError``、人が入れた数式は既定でエラーになる。

        シート名は ``PY_``、テーブル名は ``PY_T_`` で始まらなければ ``ExcelError``。
        接頭辞は comken が補わないので、呼び出し側が接頭辞込みで書く。

        Args:
            sheet_name: シート名（``PY_`` 始まり）。
            table_name: テーブル名（``PY_T_`` 始まり）。
            table: 書き込む ``Table``。

        Raises:
            TableError: ``engine='com'`` で開いたインスタンスで呼ばれたとき。
            ExcelError: 読み取り専用のとき、接頭辞が無いとき、既存テーブルの
                見出しに無い列が含まれるとき、既存テーブルに人が入れた数式があるとき。
        """
        if self._engine == "com":
            self._ensure_open()
            raise _engine_not_supported_error("write")
        self._ensure_writable("write")
        self._ensure_python_names_for_write(sheet_name, table_name)
        sheet = self._sheet_for_write(sheet_name)
        existing = sheet._find_table(table_name)
        if existing is None:
            sheet.create_table(table_name, table)
            logger.debug(
                "write: テーブルを新規作成しました: sheet=%s table=%s", sheet_name, table_name
            )
            return
        existing.replace(table)
        logger.debug(
            "write: 既存テーブルを置き換えました: sheet=%s table=%s", sheet_name, table_name
        )

    def _sheet_for_write(self, name: str) -> Sheet:
        """``write`` 用にシートを用意する。無ければ作り、あればそのまま返す。

        ``create_sheet`` と違い、同名シートがあっても止めない。``write`` は
        同じコードを何度でも実行できるようにするのが目的なため。既にシートが
        あるときは、シート内の他のテーブルや書式に触れずにそのまま使う。
        """
        assert self._workbook is not None
        if name in self._workbook.sheetnames:
            logger.debug("既存のシートを使います: name=%s", name)
            return Sheet(self, self._workbook[name])
        return self._new_sheet(name)

    @classmethod
    def _ensure_python_sheet_name(cls, name: str, usage: str) -> None:
        """Python が管理するシート名（``PY_`` 始まり）か確かめる。

        接頭辞は comken が補わない。接頭辞が無いまま作ると、コードに書いた
        文字と Excel 上の名前が食い違うため、ここで止める。
        """
        if name.startswith(cls.PY_PREFIX):
            return
        raise ExcelError(
            f"シート名「{name}」は {cls.PY_PREFIX} で始まっていません。\n"
            f"Python が書き換えるシートは接頭辞込みで書いてください: {usage}"
        )

    def _ensure_python_names_for_write(self, sheet_name: str, table_name: str) -> None:
        """``write`` のシート名とテーブル名が Python 管理の接頭辞か確かめる。"""
        correct_sheet = (
            sheet_name if sheet_name.startswith(self.PY_PREFIX) else f"{self.PY_PREFIX}{sheet_name}"
        )
        correct_table = (
            table_name
            if table_name.startswith(Sheet.PY_TABLE_PREFIX)
            else f"{Sheet.PY_TABLE_PREFIX}{table_name}"
        )
        usage = f'write("{correct_sheet}", "{correct_table}", table)'
        self._ensure_python_sheet_name(sheet_name, usage)
        Sheet._ensure_python_table_name(table_name, usage)

    def _ensure_python_table_target(self, sheet_name: str, table_name: str) -> None:
        """書き込み先が Python 管理のシート・テーブルか確かめる。

        ODBC・人・VBA が作った表へ Python が書き込まないよう、書き込み前に
        シート名とテーブル名の接頭辞を両方確かめる。読むだけなら接頭辞は
        なくてよい（``Sheet.table()`` はどのシートでも呼べる）。
        セルへの書き込み（``Sheet.write_value`` など）は表ではないので対象外。
        """
        if not sheet_name.startswith(self.PY_PREFIX):
            raise ExcelError(
                f"シート「{sheet_name}」は {self.PY_PREFIX} で始まっていません。\n"
                "Python が書き換えられるのは Python 管理のシートだけです。"
                f"\n対処: {self.PY_PREFIX} 接頭辞付きのシートへ書き込むか、"
                "読み取りだけ（read）を使ってください。"
            )
        if not table_name.startswith(Sheet.PY_TABLE_PREFIX):
            raise ExcelError(
                f"テーブル「{table_name}」は {Sheet.PY_TABLE_PREFIX} で始まっていません。\n"
                "Python が書き換えられるのは Python 管理のテーブルだけです。"
                f"\n対処: {Sheet.PY_TABLE_PREFIX} 接頭辞付きのテーブルへ書き込むか、"
                "読み取りだけ（read）を使ってください。"
            )

    def _table_name_for(self, sheet_name: str) -> str:
        """シート名から、``write`` に渡すテーブル名（``PY_T_`` 始まり）を作る。"""
        return f"{Sheet.PY_TABLE_PREFIX}{sheet_name.removeprefix(self.PY_PREFIX)}"

    def create_sheet(self, name: str) -> Sheet:
        """指定名の空のシートを作成する。名前はそのまま使う（接頭辞を補わない）。

        Python が書き込むテーブルを置くシートは ``PY_`` で始まる名前にする
        （``Sheet.create_table`` が確かめる）。セルや書式だけを扱う帳票のシートは
        どんな名前でもよい。同名のシートが既にあると ``ExcelError``
        （無ければ作り、あれば置き換えるなら ``write``）。
        """
        if self._engine == "com":
            self._ensure_open()
            raise _engine_not_supported_error("create_sheet")
        self._ensure_writable("create_sheet")
        assert self._workbook is not None
        if name in self._workbook.sheetnames:
            # 上書きはしない。作り直したい人へ選択肢を示す
            # （消す / 別の名前 / 既にあるシートを使う / write で置き換える）。
            raise ExcelError(
                f"シート「{name}」は既に存在します。\n"
                "作り直す場合は、ファイルを消してから実行するか、"
                "別のシート名を指定してください。\n"
                f'既にあるシートを使う場合は sheet("{name}") で取得できます。\n'
                f"無ければ作り、あれば置き換える場合は "
                f'write("{name}", "{self._table_name_for(name)}", table) を使ってください。'
            )
        return self._new_sheet(name)

    def _new_sheet(self, name: str) -> Sheet:
        """名前付きのシートを新規作成して ``Sheet`` を返す（``create_sheet`` / ``write`` 用）。"""
        assert self._workbook is not None
        _check_sheet_name(name)
        worksheet = self._workbook.create_sheet(name)
        self._mark_dirty()
        logger.debug("シートを作成しました: name=%s", name)
        return Sheet(self, worksheet)

    def _read_range_with_com(
        self, sheet_name: str, min_col: int, min_row: int, max_col: int, max_row: int
    ) -> list[tuple[Any, ...]]:
        """実テーブル範囲だけをCOMの計算値で読む。"""
        logger.debug(
            "_read_range_with_com を呼び出します: sheet=%s "
            "min_col=%d min_row=%d max_col=%d max_row=%d",
            sheet_name,
            min_col,
            min_row,
            max_col,
            max_row,
        )
        if self._is_dirty:
            self._prepare_com_working_copy()
        self._sync_working_file()
        from comken.toolbox.windows.excel_com import ExcelCOMHandler, to_plain_value

        with ExcelCOMHandler(self._working_path, local_copy_threshold_mb=0) as excel_com:
            rows = excel_com.read_block(sheet_name, min_col, min_row, max_col, max_row)
        # openpyxl で読んだときと同じ値にそろえる（COM は整数も 1001.0 で返すため）
        return [tuple(to_plain_value(value) for value in row) for row in rows]

    def _read_sheet_with_com(self, sheet_name: str, min_row: int) -> list[tuple[Any, ...]]:
        """Excel 実機で再計算した値を、見出し行を含む行タプルのリストで読む。

        ``_read_range_with_com`` と同じ値にそろえる（COM は整数も ``1001.0`` で返すため
        ``to_plain_value`` を通す）。読む範囲は COM 側の ``UsedRange`` で決める
        （openpyxl でブック全体を開かずに済むため）。全セルが空の行は捨てる
        （見出しの判定を openpyxl の経路とそろえるため）。
        """
        if self._is_dirty:
            self._prepare_com_working_copy()
        self._sync_working_file()
        from comken.toolbox.windows.excel_com import ExcelCOMHandler, to_plain_value

        with ExcelCOMHandler(self._working_path, local_copy_threshold_mb=0) as excel_com:
            rows = excel_com.read_row_values(sheet_name, min_row)
        return [
            tuple(to_plain_value(value) for value in row)
            for row in rows
            if not all(value is None for value in row)
        ]

    @property
    def com_handler(self) -> ExcelCOMHandler:
        """engine='com' で開いている内部の ``ExcelCOMHandler`` を返す。

        ``run_macro`` / ``save_as``（パスワード付き保存）など、Phase 1 で
        共通化しない COM 機能への直接アクセス用。``engine='openpyxl'`` の
        インスタンスで触ると ``TableError`` で止める。
        """
        self._ensure_open()
        if self._com_handler is None:
            raise _engine_openpyxl_only_error("com_handler")
        return self._com_handler

    @measure
    def list_sheets(self) -> list[str]:
        """全シートの名前をブック内の順序で返す。

        ``engine`` によらず同じシグネチャで使える薄い API。「``list_``」の動詞は、
        シート名一覧を順序通り返す操作のため例外的に許容する。
        """
        if self._engine == "com":
            self._ensure_open()
            com_handler = self._com_handler
            assert com_handler is not None  # _ensure_open で開いた後は必ず設定済み
            sheets = [sheet.Name for sheet in com_handler._wb.Sheets]
            logger.debug("シート一覧を取得しました (COM): count=%d", len(sheets))
            return sheets
        self._ensure_normal_workbook()
        workbook = self._workbook
        assert workbook is not None  # _ensure_normal_workbook の後は必ず Workbook が開く
        sheets = list(workbook.sheetnames)
        logger.debug("シート一覧を取得しました (openpyxl): count=%d", len(sheets))
        return sheets

    @measure
    def count_sheets(self) -> int:
        """シート数を返す。"""
        if self._engine == "com":
            self._ensure_open()
            com_handler = self._com_handler
            assert com_handler is not None  # _ensure_open で開いた後は必ず設定済み
            count = int(com_handler._wb.Sheets.Count)
            logger.debug("シート数を取得しました (COM): count=%d", count)
            return count
        self._ensure_normal_workbook()
        workbook = self._workbook
        assert workbook is not None  # _ensure_normal_workbook の後は必ず Workbook が開く
        count = len(workbook.sheetnames)
        logger.debug("シート数を取得しました (openpyxl): count=%d", count)
        return count

    @measure
    def last_row(self, sheet_name: str) -> int:
        """指定シートの最終データ行の番号を返す（1 始まり）。

        openpyxl は ``Worksheet.max_row`` を使う。COM は ``ExcelCOMHandler.last_row``
        の ``UsedRange`` 計算を使う（数式が入ったセルも含む最終行）。
        """
        if self._engine == "com":
            self._ensure_open()
            com_handler = self._com_handler
            assert com_handler is not None  # _ensure_open で開いた後は必ず設定済み
            last = com_handler.last_row(sheet_name)
            logger.debug("最終行を取得しました (COM): sheet=%s last_row=%d", sheet_name, last)
            return last
        self._ensure_normal_workbook()
        workbook = self._workbook
        assert workbook is not None  # _ensure_normal_workbook の後は必ず Workbook が開く
        if sheet_name not in workbook.sheetnames:
            raise SheetNotFoundError(sheet_name, workbook.sheetnames)
        worksheet = workbook[sheet_name]
        last = int(worksheet.max_row)
        logger.debug("最終行を取得しました (openpyxl): sheet=%s last_row=%d", sheet_name, last)
        return last

    @measure
    def has_sheet(self, name: str) -> bool:
        """指定した名前のシートが存在するか返す。"""
        if self._engine == "com":
            self._ensure_open()
            com_handler = self._com_handler
            assert com_handler is not None  # _ensure_open で開いた後は必ず設定済み
            result = any(sheet.Name == name for sheet in com_handler._wb.Sheets)
            logger.debug("シート存在を確認しました (COM): name=%s exists=%s", name, result)
            return result
        self._ensure_normal_workbook()
        workbook = self._workbook
        assert workbook is not None  # _ensure_normal_workbook の後は必ず Workbook が開く
        result = name in workbook.sheetnames
        logger.debug("シート存在を確認しました (openpyxl): name=%s exists=%s", name, result)
        return result

    def convert_range_to_table(
        self,
        sheet_name: str,
        *,
        range: str,
        table_name: str,
        header_row: int | None = None,
    ) -> ExcelTable:
        """既存のセル範囲を Excel テーブルに変換する。安全に判定できない場合はエラーで止める。

        既存のセル値をそのままテーブル化する。``Sheet.create_table`` が「新規に
        ``Table`` を書き込んで作る」のに対し、こちらは「既に書き込まれている表を
        Excel テーブルとして登録する」操作。どのシートでも利用可能で、
        接頭辞は補わない（指定された名前をそのまま使う）。

        自動判定は限定的にする: ``header_row`` 未指定のとき ``range`` の先頭行に
        結合セルがあれば次の行を見出しとする（A2 ルール）。それ以外の推定
        （フォントサイズ差・空白判定など）は行わない。``header_row`` を明示する
        ほうが事故が少ない。

        Args:
            sheet_name: 対象のシート名。
            range: テーブル化するセル範囲（例: ``"A1:E100"``）。必須。
            table_name: 登録するテーブル名。Excel の命名規則に従う必要がある。
            header_row: 見出し行の番号（1 始まり）。``None`` のとき A2 ルールで推定。

        Returns:
            作成された ``ExcelTable``。

        Raises:
            TableError: ``engine='com'`` で開いたインスタンスで呼ばれたとき。
            InvalidTableInputError: 範囲・結合・空データ行のいずれかが条件違反のとき。
            ExcelError: 見出し行に空セルがある／同じ名前が複数あるとき、
                ``table_name`` が命名規則に合わない／既存テーブル名と衝突するとき。
        """
        self._ensure_open()
        if self._engine != "openpyxl":
            # engine='com' では Worksheet を保持しないため、openpyxl の Table オブジェクトを
            # 作成するこの API は対応しない。COM 経路でテーブル化したい場合は openpyxl で
            # 開いたブックで実行してから COM で読む、という流れにする。
            # 他の engine 限定 API（sheet() など）と同じく TableError で統一する。
            raise TableError(
                "convert_range_to_table は openpyxl で開いたブックでのみ対応しています。"
                "engine='openpyxl' で開いてください。"
                "\n対処: 対象が読み取り専用でないか、指定したテーブル名が正しいか確認してください。"
            )
        self._ensure_writable("convert_range_to_table")
        self._ensure_normal_workbook()
        workbook = self._workbook
        assert workbook is not None  # _ensure_normal_workbook の後は必ず Workbook が開く
        if sheet_name not in workbook.sheetnames:
            raise SheetNotFoundError(sheet_name, workbook.sheetnames)
        worksheet = workbook[sheet_name]
        logger.debug(
            "convert_range_to_table を開始: sheet=%s range=%s table_name=%s header_row=%s",
            sheet_name,
            range,
            table_name,
            header_row,
        )
        _min_col, _min_row, range_max_col, range_max_row, header_row, _header_cells = (
            validate_range_for_table(worksheet, range, header_row)
        )
        # ``table_name`` が Excel の命名規則を満たすこと。
        Sheet._validate_table_name(table_name)
        # 変換先のテーブル名が既存テーブルと衝突しないこと。
        # ``Sheet.create_table`` と異なり接頭辞は補わない
        # （人が作った既存の表をそのままテーブル化するため）。
        if table_name in worksheet.tables:
            raise ExcelError(
                f"テーブル「{table_name}」は既に存在します。\n別のテーブル名を指定してください。"
            )
        # 既存値はそのままで ``Table`` 定義だけを書き加える。
        first_cell = f"{get_column_letter(_min_col)}{header_row}"
        last_cell = f"{get_column_letter(range_max_col)}{range_max_row}"
        ref = f"{first_cell}:{last_cell}"
        add_table_definition(worksheet, table_name, ref)
        self._mark_dirty()
        logger.debug(
            "convert_range_to_table が完了しました: table_name=%s ref=%s header_row=%d",
            table_name,
            ref,
            header_row,
        )
        return ExcelTable(self, worksheet, table_name)

    def close(self, *, save: bool = True) -> None:
        """ブックを閉じる。通常はwithの正常終了時に変更を自動保存する。"""
        if self._is_closed or not self._is_open:
            return
        logger.debug(
            "Excel をクローズします: path=%s save=%s is_dirty=%s",
            self.path,
            save,
            self._is_dirty,
        )
        try:
            if save and self._is_dirty:
                self.save()
        finally:
            if self._workbook is not None:
                self._workbook.close()
            self._close_stream_workbooks()
            # engine='com' で開いていた場合は ExcelCOMHandler を閉じる。
            # ExcelCOMHandler.close() は2回呼んでも安全な実装なので、ここで再代入だけ行う。
            if self._com_handler is not None:
                self._com_handler.close()
                self._com_handler = None
            self._is_closed = True
            self._is_open = False
            if self._local_copy_path is not None:
                # engine='com' のときは Excel がまだ作業コピーをつかんでいることがあるため、
                # 手放すまで待って消す
                remove_local_copy(self._local_copy_path)

    def _close_stream_workbooks(self) -> None:
        """読み取り用に開いたままにしているストリームの Workbook を閉じる。"""
        for workbook in (self._stream_workbook, self._stream_workbook_data_only):
            if workbook is not None:
                workbook.close()
        self._stream_workbook = None
        self._stream_workbook_data_only = None

    @measure
    def save(self) -> None:
        """変更を元ファイルへ保存する。

        長い処理の途中で確定したいときに使う。``with`` を分けて閉じ開きすると、
        共有サーバー上のファイルではロックや同期の問題を自分で作り出すことになるため、
        この経路を残している。``save()`` の後に変更がなければ ``with`` 終了時に
        再保存はしない（``_is_dirty`` で判定）。

        Raises:
            ExcelError: 元のブックに、openpyxl で保存すると消えるもの（Power Query・
                図形・スライサー・フォームコントロールなど）がある場合。元ファイルは変えない。
        """
        self._ensure_open()
        if self._engine == "com":
            # engine='com' 経路では変更しない設計のため保存経路は用意しない。
            # 保存したい場合は ``excel.com_handler.save()`` を使う。
            raise _engine_not_supported_error("save")
        self._ensure_normal_workbook()
        assert self._workbook is not None
        if self._read_only or not self._is_dirty:
            logger.debug(
                "save をスキップしました: path=%s read_only=%s is_dirty=%s",
                self.path,
                self._read_only,
                self._is_dirty,
            )
            return
        # dry-run でも止める。試しに流した時点で、本番で保存できないことに気づけるようにする
        lost_parts = _parts_lost_by_openpyxl(self.path)
        if lost_parts:
            raise ExcelError(
                f"保存すると次のものが消えるため、Excel を保存しませんでした: {self.path}\n"
                f"  消えるもの: {'、'.join(lost_parts)}\n"
                "元ファイルは変更していません。"
                "\n対処: このブックは ExcelCOMHandler で開いて保存してください"
                "（comken の Excel は openpyxl で保存するため、これらを残せません）。"
                "Python で書いた表を取り込みたいときは、別のブックに書き出して、"
                "このブックから Power Query などで読み込んでください。"
            )
        if is_dry_run():
            logger.debug("dry-run のため save をスキップします: %s", self.path)
            dry_run_log("Excel を保存: %s", self.path)
            return
        logger.debug("Excel を保存します: path=%s", self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        original_vba = self._vba_digest(self.path)
        # 先に read() していると、自分が開いたままのファイルを置き換えられない（Windows）
        self._close_stream_workbooks()
        with atomic_write(self.path) as temporary_path:
            self._workbook.save(temporary_path)
            verification = None
            try:
                verification = load_workbook(
                    temporary_path,
                    read_only=True,
                    keep_vba=self.path.suffix.casefold() in {".xlsm", ".xltm"},
                )
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as error:
                logger.debug(
                    "保存後の検証に失敗しました: path=%s temporary=%s",
                    self.path,
                    temporary_path,
                )
                raise ExcelError(
                    f"保存予定のExcelファイルを検証できませんでした: {self.path}\n"
                    f"元ファイルは変更していません。（詳細: {error}）"
                    "\n対処: 空き容量・Excel のバージョン整合性・VBA の保存形式"
                    "（.xlsm になっているか）を確認して再実行してください。"
                ) from error
            finally:
                if verification is not None:
                    verification.close()
            if original_vba is not None and self._vba_digest(temporary_path) != original_vba:
                logger.debug(
                    "保存後に VBA バイナリが変化しました: path=%s",
                    self.path,
                )
                raise ExcelError(
                    f"VBAを保持できないためExcelを保存しませんでした: {self.path}\n"
                    "元ファイルは変更していません。管理者に連絡してください。"
                )
        self._is_dirty = False
        # 明示 save() 後も with 内でCOM操作を続けられる。次のCOM利用時に
        # 保存後の原本からローカル作業コピーを同期し、古い値を開かない。
        self._working_copy_is_stale = self._working_path != self.path
        logger.debug(
            "Excel の保存が完了しました: path=%s working_copy_is_stale=%s",
            self.path,
            self._working_copy_is_stale,
        )

    @measure
    def run_macro(self, macro_name: str) -> None:
        """Excel COMへ一時的に昇格してVBAマクロを実行する。

        COMには元ファイルではなく作業ファイルを渡す。ローカルコピー利用時にも、
        例外終了なら元ファイルを変更しないというwithの契約を守るためである。
        """
        if self._engine == "com":
            self._ensure_open()
            # engine='com' のブックは既に COM で開かれている。COM 専用 API
            # （``excel.com_handler.run_macro``）を使ってもらう。
            raise _engine_not_supported_error("run_macro")
        self._ensure_writable("run_macro")
        if is_dry_run():
            logger.debug(
                "dry-run のためマクロ実行をスキップします: macro=%s path=%s",
                macro_name,
                self.path,
            )
            dry_run_log("Excel マクロを実行: %s (%s)", macro_name, self.path)
            return
        logger.debug("Excel マクロを実行します: macro=%s path=%s", macro_name, self.path)
        self._prepare_com_working_copy()
        self._sync_working_file()
        from comken.toolbox.windows.excel_com import ExcelCOMHandler

        with ExcelCOMHandler(self._working_path, local_copy_threshold_mb=0) as excel_com:
            excel_com.run_macro(macro_name)
            excel_com.save()
        self._reload_workbook()
        self._is_dirty = True
        logger.debug("Excel マクロの実行が完了しました: macro=%s", macro_name)

    def read(
        self,
        sheet_name: str,
        *,
        header_row: int = 1,
        force_com: bool = False,
    ) -> Table:
        """見出し行をキーに計算結果を読み ``Table`` で返す。未計算時だけCOMへ昇格する。

        ``header_row`` で見出し行の番号を指定する。既定は 1（先頭行）。
        ``force_com=True`` でキャッシュを無視して Excel 実機で強制再計算させる
        （数式の計算結果が保存されていないブックでも、Excel で計算し直した値を返す）。
        ``Excel(types=...)`` に書いた列だけ変換関数を通す（書いていない列はセルの値を
        そのまま返す。``read_table`` と同じ規則）。

        engine='com' で開いたブックは、内部で保持している ``ExcelCOMHandler`` に
        そのまま委譲する（COM で再計算済みの値を読む）。

        Args:
            sheet_name: シート名。
            header_row: 見出し行の番号（1 始まり)。既定は 1。
            force_com: ``True`` でキャッシュを無視して Excel 実機で強制再計算。

        Returns:
            シートの内容を表す ``Table``。全セルが空の行は除外される。
        """
        self._ensure_open()
        Sheet._validate_header_row(header_row)
        if self._engine == "com":
            # engine='com' は「COM 専用で読む」前提なので ``force_com`` は実質無効。
            # 受け取って無視しても害はないため、エラーにはせず握りつぶす。
            from comken.toolbox.windows.excel_com import to_plain_value

            assert self._com_handler is not None  # _ensure_open の後に必ず設定済み
            com_table = self._com_handler.read(sheet_name, header_row=header_row)
            # openpyxl 経路と同じ値にそろえる（COM は整数も 1001.0 で返すため）
            table = Table(
                com_table.columns,
                [
                    {column: to_plain_value(value) for column, value in row.items()}
                    for row in com_table
                ],
                types=self._types,
            )
            logger.debug(
                "read を実行しました (COM): sheet=%s header_row=%d rows=%d",
                sheet_name,
                header_row,
                len(table),
            )
            return table
        self._ensure_sheet_exists(sheet_name)
        if force_com:
            # キャッシュを無視して Excel 実機で再計算した値を読む
            rows = self._read_sheet_with_com(sheet_name, header_row)
        else:
            rows = self._computed._read_computed_rows(sheet_name, header_row)
        if not rows:
            logger.debug(
                "read: シートにデータ行がありませんでした: sheet=%s header_row=%d",
                sheet_name,
                header_row,
            )
            return Table([], [])
        table = table_from_rows(rows, self._types, sheet_name)
        logger.debug(
            "read を実行しました (openpyxl): sheet=%s header_row=%d data_rows=%d",
            sheet_name,
            header_row,
            len(table),
        )
        return table

    def read_table(self, name: str, *, force_com: bool = False) -> Table:
        """Excel のテーブルをテーブル名だけで読み、``Table`` で返す。

        テーブル名はブック全体で重複しないので、シート名は要らない。
        ``engine="openpyxl"`` でも ``engine="com"`` でも同じ書き方・同じ値で読める
        （COM の ``1001.0`` は ``1001`` に、日時はタイムゾーンなしにそろえる）。
        値の規則は ``Sheet.table(name).read()`` と同じ（セルの値のまま、空は ``""``、
        ``types`` の列だけ変換）。

        書き込むときは ``replace_table`` / ``append_table`` / ``write`` を使う。

        Args:
            name: Excel のテーブル名（接頭辞は補わない）。
            force_com: ``True`` でキャッシュを無視して Excel 実機で再計算した値を読む
                （openpyxl のとき。COM のときは常に Excel の値を読む）。

        Raises:
            ExcelError: その名前のテーブルがブックに無い（あるテーブル名を出す）。
                見出しに空のセル・重複がある。

        Example:
            >>> with Excel("顧客.xlsx", read_only=True) as excel:  # doctest: +SKIP
            ...     customers = excel.read_table("顧客")
        """
        self._ensure_open()
        if self._engine == "com":
            from comken.toolbox.windows.excel_com import to_plain_value

            assert self._com_handler is not None  # _ensure_open の後に必ず設定済み
            rows = [
                tuple(to_plain_value(value) for value in row)
                for row in self._com_handler.read_table_rows(name)
            ]
            table = table_from_rows(rows, self._types, name)
            logger.debug("read_table を実行しました (COM): table=%s rows=%d", name, len(table))
            return table
        return self._excel_table(name, "read_table").read(force_com=force_com)

    def iter_rows(self, sheet_name: str, *, header_row: int = 1) -> Iterator[Row]:
        """シートの行を 1 行ずつ ``{列名: 値}`` の dict で流す（大きなシート向け）。

        ``read()`` と違って表をメモリに作らず、ブック全体も読み込まない（ストリームで読む）。
        ``Sheet.iter_rows()`` と同じ規則で、こちらはシート名だけで呼べる。
        ``sheet("…").iter_rows()`` は ``sheet()`` の時点でブック全体を読み込むので、
        大きなシートではこちらを使う。

        - ``Excel(path, read_only=True)`` で開いたときだけ使える（それ以外は ``ExcelError``）
        - 見出しの空セル・重複は呼んだ時点で止める
        - 空のセルは ``""``。数式は保存済みの計算値。計算値が無い数式に当たったら ``ExcelError``
        - 全部空の行は飛ばす。途中で ``break`` してもブックは閉じる

        Raises:
            SheetNotFoundError: ``sheet_name`` のシートが無い。
        """
        if self._engine == "com":
            self._ensure_open()
            raise _engine_not_supported_error("iter_rows")
        self._ensure_open()
        if not self._read_only:
            raise iter_rows_requires_read_only_error()
        Sheet._validate_header_row(header_row)
        # 見出し検証は **呼んだ時点で** 発火させる必要があるため、生成器ではなく
        # この時点で 2 本のストリーム Workbook を開き、見出しを読んで検証まで
        # 済ませる。検証中の例外は両 Workbook を閉じてから再送する
        # （閉じずに放置すると Windows で zip ハンドルがファイルに
        # 居座り、リネームすらできない）。
        workbook = self._computed._open_single_stream_workbook(data_only=True)
        formula_workbook = self._computed._open_single_stream_workbook(data_only=False)
        try:
            if sheet_name not in workbook.sheetnames:
                raise SheetNotFoundError(sheet_name, workbook.sheetnames)
            cached_iter = workbook[sheet_name].iter_rows(min_row=header_row, values_only=True)
            formula_iter = formula_workbook[sheet_name].iter_rows(
                min_row=header_row, values_only=True
            )
            headers = Sheet._iter_rows_read_and_validate_header(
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
            "Excel.iter_rows: sheet=%s header_row=%d columns=%d",
            sheet_name,
            header_row,
            len(headers),
        )
        # 見出し行を既に消費した cached_iter / formula_iter をそのまま引き継ぎ、
        # 残りの行を 1 行ずつ ``dict`` で流す。最後まで進めば / ``break`` すれば
        # ``finally`` で workbook が閉じられる。
        return Sheet._iter_rows_yield(
            workbook,
            formula_workbook,
            cached_iter,
            formula_iter,
            headers,
            header_row + 1,
        )

    def replace_table(
        self,
        name: str,
        rows: list[Row] | Table,
        *,
        allow_formula_overwrite: bool = False,
    ) -> None:
        """テーブル名だけで指定して、テーブルの中身全体を置き換える。

        ``read_table`` と同じく、テーブル名はブック全体で一意なのでシート名は要らない。
        中身は ``ExcelTable.replace`` と同じ（既存の見出しに無い列・人が入れた数式で止まる、
        シート ``PY_``・テーブル ``PY_T_`` でなければ ``ExcelError``）。テーブルがまだ無いときは
        ``write(sheet_name, table_name, table)`` で作る。

        Args:
            name: テーブル名（``PY_T_`` 始まり）。
            rows: 新しい中身。
            allow_formula_overwrite: ``True`` で、人が入れた数式を値で上書きしてよい。

        Raises:
            TableError: ``engine='com'`` で開いたとき（書き込みは openpyxl だけ）。
            ExcelError: テーブルが無い、接頭辞が無い、見出しに無い列がある、数式がある。
        """
        if self._engine == "com":
            self._ensure_open()
            raise _engine_not_supported_error("replace_table")
        table = self._excel_table(name, "replace_table")
        table.replace(rows, allow_formula_overwrite=allow_formula_overwrite)

    def append_table(
        self,
        name: str,
        rows: list[Row] | Row | Table,
        *,
        allow_formula_overwrite: bool = False,
    ) -> None:
        """テーブル名だけで指定して、テーブルの末尾へ行を足す。

        中身は ``ExcelTable.append`` と同じ（シート ``PY_``・テーブル ``PY_T_`` でなければ
        ``ExcelError``）。

        Args:
            name: テーブル名（``PY_T_`` 始まり）。
            rows: 足す行（``Table``、1 行の dict、行のリスト）。
            allow_formula_overwrite: ``True`` で、数式の列にも値を書いてよい。

        Raises:
            TableError: ``engine='com'`` で開いたとき（書き込みは openpyxl だけ）。
            ExcelError: テーブルが無い、接頭辞が無い、数式の列に値を書こうとした。
        """
        if self._engine == "com":
            self._ensure_open()
            raise _engine_not_supported_error("append_table")
        table = self._excel_table(name, "append_table")
        table.append(rows, allow_formula_overwrite=allow_formula_overwrite)

    def _excel_table(self, name: str, operation: str) -> ExcelTable:
        """テーブル名から ``ExcelTable`` を探す（openpyxl のとき。シートは問わない）。"""
        self._ensure_open()
        self._ensure_normal_workbook()
        assert self._workbook is not None
        for worksheet in self._workbook.worksheets:
            if name in worksheet.tables:
                logger.debug(
                    "%s: テーブルを見つけました: table=%s sheet=%s",
                    operation,
                    name,
                    worksheet.title,
                )
                return ExcelTable(self, worksheet, name)
        names = [table for worksheet in self._workbook.worksheets for table in worksheet.tables]
        raise ExcelError(
            f"テーブルが見つかりません: {name}  存在するテーブル: {names}\n"
            "対処: エラーに表示された既存テーブル名を確認してください。"
        )

    def _ensure_open(self) -> None:
        if not self._is_open or self._is_closed:
            raise _table_not_open_error("Excel")

    def _ensure_normal_workbook(self) -> None:
        """通常モード Workbook がまだなら遅延オープンする。

        書き込み用 ``Excel`` では ``__enter__`` で既に開いている。``read_only`` の
        Excel では ``Sheet.table()`` / セル属性アクセスなど Worksheet を必要とする
        経路で呼ばれたときだけ開く。``read_only`` 経路の ``_read_computed_rows`` は
        このメソッドを呼ばないため、通常 Workbook を開かない。
        """
        self._ensure_open()
        if self._workbook is not None:
            return
        if self._working_path.exists():
            self._workbook = load_workbook_or_explain(self._working_path, self.path)
            logger.debug(
                "_ensure_normal_workbook: 遅延オープンしました: working_path=%s",
                self._working_path,
            )
        else:
            if self._read_only:
                logger.debug(
                    "_ensure_normal_workbook: 読み取り専用ブックが存在しません: %s",
                    self.path,
                )
                raise ComkenFileNotFoundError(
                    "Excel ファイル",
                    self.path,
                    "パスが正しいか、ファイルが存在するかを確認してください。",
                )
            self._workbook = Workbook()
            logger.debug(
                "_ensure_normal_workbook: 新規 Workbook を用意しました: working_path=%s",
                self._working_path,
            )

    def _mark_dirty(self) -> None:
        self._ensure_writable("書き込み")
        self._is_dirty = True

    def _ensure_sheet_exists(self, sheet_name: str) -> None:
        """読もうとするシートがブックに実在するか確かめる。

        シート名をそのまま openpyxl へ渡すと、無い名前のとき素の
        ``KeyError``  (``Worksheet ... does not exist.``) になり、原因も
        対処も分からなかった。``last_row()`` と同じ ``SheetNotFoundError`` に
        変えて、既存シート名一覧を利用者へ見せる。
        """
        sheet_names = self._sheet_names()
        if sheet_name not in sheet_names:
            raise SheetNotFoundError(sheet_name, sheet_names)

    def _reads_from_memory(self) -> bool:
        """作業ファイルが今の内容を持っておらず、メモリ上の Workbook から読むべきか。

        書き込んだ後・``save()`` の後の作業コピー（保存先は元のファイル）・新規ブックが当たる。
        """
        return self._is_dirty or self._working_copy_is_stale or not self._working_path.exists()

    def _sheet_names(self) -> list[str]:
        """ブックに実在するシート名一覧を返す。

        どこから読むかは ``_cached_rows`` と同じ判定にそろえる（``_reads_from_memory``）。
        ``read_only=True`` の読み取りで通常 Workbook を余計に開かないため。
        """
        if self._reads_from_memory():
            self._ensure_normal_workbook()
            assert self._workbook is not None
            return list(self._workbook.sheetnames)
        return list(self._computed._open_stream_workbook(data_only=True).sheetnames)

    def _ensure_writable(self, operation: str) -> None:
        self._ensure_normal_workbook()
        if self._read_only:
            raise ExcelError(f"read_only=True のExcelでは{operation}できません。")

    def _sync_working_file(self) -> None:
        """COMへ渡す前に現在状態を作業ファイルへ同期する。"""
        if self._working_copy_is_stale and self.path.exists():
            shutil.copy2(self.path, self._working_path)
            self._working_copy_is_stale = False
            logger.debug(
                "_sync_working_file: 元ファイルから作業ファイルを再同期しました: src=%s dst=%s",
                self.path,
                self._working_path,
            )
        working_file_is_empty = (
            not self._working_path.exists() or self._working_path.stat().st_size == 0
        )
        if self._is_dirty or working_file_is_empty:
            logger.debug(
                "_sync_working_file: 作業ファイルを Workbook から書き出します: "
                "path=%s is_dirty=%s empty=%s",
                self._working_path,
                self._is_dirty,
                working_file_is_empty,
            )
            # このメソッドは3箇所（_read_range_with_com/run_macro/_read_computed_rows）
            # から呼ばれ、いずれも self._workbook が None のまま到達しうる経路がある
            # （_ensure_open() は状態フラグの検査のみで self._workbook を保証しない）。
            # そのため assert はここ（実際に使う直前）に置き、使わない分岐では
            # 評価しない。
            assert self._workbook is not None
            self._workbook.save(self._working_path)
            self._working_copy_is_stale = False

    def _prepare_com_working_copy(self) -> None:
        """マクロの変更を正常終了まで元ファイルから隔離する作業コピーを用意する。"""
        if self._local_copy_path is not None:
            return
        if self.path.exists():
            # 書き込み経路では UNC かどうかに関係なく作業コピーを用意する（既に使って
            # いるケースに加え、読み取り専用 Excel でマクロを呼ぶ非常経路もここに来る）。
            # docs/ARCHITECTURE.md §6 と同じくサイズ無制限でコピーする。
            self._working_path, self._local_copy_path = copy_to_local_if_large(
                self.path, threshold_mb=0
            )
            # ``copy_to_local_if_large(threshold_mb=0)`` は ``(src, None)`` を返す
            # 設計のため、UNC で確実にコピーするために ``_force_local_copy`` で
            # 取り直す。
            if self._local_copy_path is None:
                self._working_path, self._local_copy_path = _force_local_copy(self.path)
            self._working_copy_is_stale = False
            logger.debug(
                "_prepare_com_working_copy: 元ファイルから作業コピーを用意しました: "
                "src=%s working=%s",
                self.path,
                self._working_path,
            )
            return
        self._working_path = new_excel_working_copy_path(self.path.suffix or ".xlsx")
        self._local_copy_path = self._working_path
        self._working_copy_is_stale = False
        logger.debug(
            "_prepare_com_working_copy: 新規ブック用の作業コピーを作成しました: working=%s",
            self._working_path,
        )

    def _reload_workbook(self) -> None:
        """通常 Workbook と stream Workbook を再読込する（COM でのマクロ実行後など）。"""
        if self._workbook is not None:
            self._workbook.close()
            self._workbook = None
        self._close_stream_workbooks()
        self._workbook = load_workbook(
            self._working_path,
            keep_vba=self.path.suffix.casefold() in {".xlsm", ".xltm"},
        )
        logger.debug(
            "_reload_workbook: ブックを再読込しました: working_path=%s", self._working_path
        )

    @staticmethod
    def _is_unc_path(path: str | Path) -> bool:
        """WindowsのUNC表記かを、ファイルの存在確認なしで判定する。"""
        return str(path).replace("/", "\\").startswith("\\\\")

    @staticmethod
    def _vba_digest(path: Path) -> bytes | None:
        """マクロ付き形式に含まれるVBAバイナリのハッシュを返す。"""
        if not path.exists() or path.suffix.casefold() not in {".xlsm", ".xltm"}:
            return None
        try:
            with ZipFile(path) as archive:
                return hashlib.sha256(archive.read("xl/vbaProject.bin")).digest()
        except KeyError:
            return None

    def _is_pristine_workbook(self) -> bool:
        # ``sheet()`` から ``_ensure_normal_workbook()`` 経由で呼ばれる前提。
        assert self._workbook is not None
        worksheet = cast(Worksheet, self._workbook.active)
        return len(self._workbook.worksheets) == 1 and worksheet["A1"].value is None
