"""comken/toolbox/access/handler.py — Microsoft Access のマクロ実行・データ出力。"""

# AccessDatabase のメソッド注釈がクラス定義後の名前を参照するため、遅延評価する。
from __future__ import annotations

import logging
import re
import shutil
import tempfile
import time
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Self

import win32com.client

from comken.core.dates import now
from comken.core.encoding import CP932, code_page
from comken.core.files.base import FileBase
from comken.core.files.ops import remove_local_copy
from comken.core.table import Table
from comken.core.timer import measure
from comken.core.types import Row
from comken.exceptions import AccessError, ComkenFileNotFoundError
from comken.runtime import dry_run_log, is_dry_run

logger = logging.getLogger(__name__)

ACCESS_EXPORT_DELIMITED = 2
ACCESS_OPEN_TABLE = 0
ACCESS_OPEN_QUERY = 1
DAO_FAIL_ON_ERROR = 128
ROWS_BATCH_SIZE = 1000
DEFAULT_BACKUP_DAYS = 0
BACKUP_DATE_FORMAT = "%Y%m%d_%H%M%S"
BACKUP_FOLDER_NAME = "backup"
# read_table() は全件を list にして返すため、この件数を超えるとメモリに厳しい。
# 大量データは iter_rows() か export_csv() を使うよう、利用者へ知らせる境界。
_LARGE_TABLE_WARNING_THRESHOLD = 50_000
# ローカルコピーを入れる一時フォルダの名前の頭。前回までの残骸を見分けるのにも使う
LOCAL_COPY_FOLDER_PREFIX = "comken_access_"
# これより古いローカルコピーのフォルダは、終わった実行の残骸とみなして消す。
# 同時に動いている別の実行のコピーを消さないよう、1日空ける
STALE_LOCAL_COPY_SECONDS = 24 * 60 * 60

# Access の TempVars に渡せる値。Access 側は null も配列も持てないため ``None`` は渡せない
TempVarValue = str | int | float | bool | date | datetime


class AccessDatabase(FileBase):
    """Access データベースを COM で操作する。

    既定ではネットワーク越しの遅延・排他・破損を避けるため、一時フォルダへコピーして開く。
    コピー上の変更は元ファイルへ反映されない。元データベースを更新するマクロを実行する場合は
    ``local_copy=False`` を指定する。この場合は開く前に日時付きバックアップを作り、
    既定では今回作った1個だけを残す。``backup_days=7`` のように日数を指定すると
    その日数分の控えを残し、``backup=False`` なら作らない。
    古い控えは新しい控えを作り終えてから消す。前回の控えから元データベースが
    変わっていなければ（サイズと更新日時が同じなら）新しい控えは作らない。
    バックアップは成功後も削除せず、自動では書き戻さない。
    復旧時は内容を確認した人が手でコピーする（自動復旧は正常なデータを古い控えで
    上書きする危険があるため）。
    バックアップ先は既定で元データベースと同じフォルダの ``backup``。
    数百 MB 以上のデータベースでは、ネットワーク越しのコピーに時間がかかる。
    ``backup_dir`` にローカルフォルダを指定すれば速くなるが、顧客情報がローカルに
    残ることを理解したうえで指定する。元データベースと同じ場所に控えを置くため、
    サーバー障害や誤削除では一緒に失われる。本格的な世代保全はサーバー側の
    バックアップに依存する。OneDrive などの同期フォルダでは控えも同期され、
    容量と帯域を消費する。

    数十万件を CSV に出す場合は、Python にデータを載せない ``export_csv()`` を使う。
    ``iter_rows()`` は逐次処理用であり、結果を ``list`` にすると全件分のメモリを消費する。
    """

    SUFFIXES = (".accdb", ".mdb")

    def __init__(
        self,
        path: str | Path,
        local_copy: bool = True,
        backup: bool | None = None,
        backup_days: int = DEFAULT_BACKUP_DAYS,
        backup_dir: str | Path | None = None,
    ) -> None:
        super().__init__(path)
        if not self.path.is_file():
            raise ComkenFileNotFoundError(
                "Access ファイル",
                self.path,
                "パスが正しいか、ファイルが存在するかを確認してください。",
            )
        if backup_days < 0:
            raise ValueError("backup_days は0以上で指定してください。")

        self._working_path = self._path
        self._backup_dir = (
            self._path.parent / BACKUP_FOLDER_NAME if backup_dir is None else Path(backup_dir)
        )
        self._local_copy_folder: Path | None = None
        # COM オブジェクトは型を持たず、閉じたあとは None になる。
        # 注釈が無いと型チェッカーが None 側だけを見て「DoCmd は無い」と言う
        self._access: Any = None
        should_backup = not local_copy if backup is None else backup

        if should_backup:
            self._backup(backup_days)
        elif not is_dry_run() and self._backup_dir.is_dir():
            _remove_expired_backups(self._backup_dir, self._path, backup_days)

        if local_copy:
            _remove_stale_local_copies()
            # TemporaryDirectory は使わない。消せなかったときに、後始末がプログラムの
            # 終わりにもう一度走って失敗するため。消すのは _close() が受け持つ
            self._local_copy_folder = Path(tempfile.mkdtemp(prefix=LOCAL_COPY_FOLDER_PREFIX))
            self._working_path = self._local_copy_folder / f"database{self._path.suffix}"
            try:
                shutil.copy2(self._path, self._working_path)
            except Exception as e:
                remove_local_copy(self._local_copy_folder)
                self._local_copy_folder = None
                raise _local_copy_error(self._path, e) from e

        # DispatchEx は利用者が手で開いている Access とは別のプロセスを起動する。
        try:
            self._access = win32com.client.DispatchEx("Access.Application")
            self._access.Visible = False
            self._access.OpenCurrentDatabase(str(self._working_path.resolve()))
        except Exception:
            self._close()
            raise
        if local_copy:
            logger.info(
                "Access ファイルをローカルにコピーして開きました。"
                "元のデータベースへの変更は反映されません: %s",
                self._path,
            )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self._close()

    @measure
    def run_macro(self, name: str) -> None:
        """Access マクロを実行する。

        元データベースを更新するマクロの場合は、初期化時に ``local_copy=False`` を指定する。
        VBA のプロシージャ／関数を実行する場合は ``run_function()`` を使う。
        """
        if is_dry_run():
            dry_run_log("Access マクロを実行: %s（%s）", name, self.path)
            return
        try:
            self._access.DoCmd.RunMacro(name)
        except Exception as e:
            raise _routine_error(name, "マクロ", e) from e

    @measure
    def run_function(self, name: str, *args: object) -> object | None:
        """VBA のプロシージャ／関数を実行する。

        元データベースを更新する処理の場合は、初期化時に ``local_copy=False`` を指定する。
        Access のマクロは別の仕組みなので、マクロには ``run_macro()`` を使う。
        dry-run 時は実行せず ``None`` を返す。
        """
        if is_dry_run():
            dry_run_log("Access VBA を実行: %s%r（%s）", name, args, self.path)
            return None
        try:
            return self._access.Run(name, *args)
        except Exception as e:
            raise _routine_error(name, "VBA", e) from e

    @measure
    def run_query(self, name: str) -> None:
        """保存済みのアクションクエリを名前で実行する。

        UPDATE・INSERT・DELETE・テーブル作成など、データを変更するクエリ向け。
        元データベースへ変更を反映する場合は、初期化時に ``local_copy=False`` を指定する。
        SELECT クエリの結果を読む場合は ``iter_rows()``、CSVへ出す場合は ``export_csv()`` を使う。
        クエリが値を必要とする場合は、先に ``set_temp_vars()`` で設定する。
        """
        self._ensure_query(name)
        if is_dry_run():
            dry_run_log("Access クエリを実行: %s（%s）", name, self.path)
            return
        try:
            # DAO_FAIL_ON_ERROR により、一部の行だけ更新して処理を続ける事故を防ぐ。
            self._access.CurrentDb().QueryDefs(name).Execute(DAO_FAIL_ON_ERROR)
        except Exception as e:
            raise _routine_error(name, "クエリ", e) from e

    def set_temp_vars(self, values: Mapping[str, TempVarValue]) -> None:
        """Access の ``TempVars`` に名前と値を設定する。

        保存済みクエリは ``[TempVars]![名前]`` で値を参照する。Python には SQL を書かず、
        クエリの名前と値だけを渡す。設定した値は ``AccessDatabase`` を閉じると消える。
        dry-run 中も実行する（セッション内の設定で、外部には影響しないため）。
        """
        # 途中の値で止まって一部だけ設定された状態にならないよう、先に全部を検査する
        checked = [_checked_temp_var(name, value) for name, value in values.items()]
        for temp_var_name, temp_var_value in checked:
            try:
                # 同名の名前は Access 側で上書きされる
                self._access.TempVars.Add(temp_var_name, temp_var_value)
            except Exception as e:
                raise _temp_vars_error(temp_var_name, e) from e

    def clear_temp_vars(self) -> None:
        """``set_temp_vars()`` で設定した値をすべて取り除く。"""
        self._access.TempVars.RemoveAll()

    @measure
    def export_csv(
        self,
        source: str,
        dst: str | Path,
        encoding: str = CP932,
    ) -> None:
        """テーブルまたはクエリを Access から直接 CSV に書き出す。

        数十万件でも Python のメモリにデータを載せない、大量件数向けの方法。
        ``encoding`` は ``cp932`` / ``utf-8-sig`` を受け付け、別名（``sjis`` /
        ``utf8`` など）は ``cp932`` / ``utf-8-sig`` にそろえる。
        クエリが値を必要とする場合は、先に ``set_temp_vars()`` で設定する。
        """
        self._ensure_source(source)
        codepage = code_page(encoding)
        destination = Path(dst)
        if is_dry_run():
            dry_run_log("Access「%s」を CSV に出力: %s", source, destination)
            return
        self._access.DoCmd.TransferText(
            ACCESS_EXPORT_DELIMITED,
            "",
            source,
            str(destination.resolve()),
            True,
            "",
            codepage,
        )

    def iter_rows(self, source: str) -> Iterator[Row]:
        """テーブルまたはクエリを辞書で1行ずつ返すジェネレータ。

        COM 往復を減らすため小さなバッチで取得する。数十万件を ``list`` にすると
        メモリを大量に使うため、CSV が目的なら ``export_csv()`` を使う。
        クエリが値を必要とする場合は、先に ``set_temp_vars()`` で設定する。
        """
        self._ensure_source(source)
        recordset = self._access.CurrentDb().OpenRecordset(source)
        try:
            field_names = [
                str(recordset.Fields.Item(index).Name) for index in range(recordset.Fields.Count)
            ]
            while not recordset.EOF:
                columns = recordset.GetRows(ROWS_BATCH_SIZE)
                if not columns:
                    break
                for values in zip(*columns, strict=True):
                    # NULL は空文字にそろえる（Table と同じ。None と空を区別しない）
                    row = zip(field_names, values, strict=True)
                    yield {name: ("" if value is None else value) for name, value in row}
        finally:
            recordset.Close()

    def read_table(self, source: str) -> Table:
        """テーブルまたはクエリをメモリ上の ``Table`` として返す。

        全行をメモリへ載せるため、大量データには ``iter_rows()`` を使う。
        ``_LARGE_TABLE_WARNING_THRESHOLD`` を超える行を読んだときは警告ログを出す。
        表として絞り込み・索引・転記を行う場合の明示的な入口。
        クエリが値を必要とする場合は、先に ``set_temp_vars()`` で設定する。

        列名は ``iter_rows()`` のイテレータから直接取れない（イテレータは
        行ごとにしか値を返さない）ため、レコードセットを別途開いて列名だけ
        先に取得する。0 件のときは ``iter_rows()`` が空ジェネレータを返すので
        ``columns`` が空になるが、Access 側にもスキーマ API が無いため
        「0 件のとき列名が空」なのは仕様として許容する。
        """
        # 列名はレコードセットを開いた最初の1回で取れるので、先に取る
        self._ensure_source(source)
        recordset = self._access.CurrentDb().OpenRecordset(source)
        try:
            field_names = [
                str(recordset.Fields.Item(index).Name) for index in range(recordset.Fields.Count)
            ]
        finally:
            recordset.Close()
        rows = list(self.iter_rows(source))
        if len(rows) > _LARGE_TABLE_WARNING_THRESHOLD:
            logger.warning(
                "AccessDatabase.read_table(%r) は %d 行を読み込みました。"
                "大量データは iter_rows() でストリーミング読み込みする方がメモリに優しいです。",
                source,
                len(rows),
            )
        return Table(field_names, rows)

    def table_names(self) -> list[str]:
        """利用可能なテーブルと保存済みクエリの名前を返す。"""
        current_data = self._access.CurrentData
        tables = []
        for index in range(current_data.AllTables.Count):
            name = str(current_data.AllTables.Item(index).Name)
            if not name.startswith("MSys"):
                tables.append(name)
        queries = [
            str(current_data.AllQueries.Item(index).Name)
            for index in range(current_data.AllQueries.Count)
        ]
        return tables + queries

    def _close(self) -> None:
        """Access を終了し、一時コピーを削除する。2回呼んでも安全。"""
        access = self._access
        self._access = None
        try:
            if access:
                access.Quit()
        finally:
            # Quit() だけでは msaccess.exe は終わらない。COM の参照が残っている間は
            # コピーをつかんだままなので、参照を手放してから消す
            del access
            local_copy_folder = self._local_copy_folder
            self._local_copy_folder = None
            if local_copy_folder:
                remove_local_copy(local_copy_folder)

    def _ensure_source(self, source: str) -> None:
        names = self.table_names()
        if source not in names:
            raise _source_not_found_error(source, names)

    def _ensure_query(self, name: str) -> None:
        query_names = [
            str(self._access.CurrentData.AllQueries.Item(index).Name)
            for index in range(self._access.CurrentData.AllQueries.Count)
        ]
        if name not in query_names:
            raise _source_not_found_error(name, query_names)

    def _backup(self, backup_days: int) -> None:
        backup_folder = self._backup_dir
        if is_dry_run():
            dry_run_log(
                "Access ファイルをバックアップ: %s → %s（保持日数: %d日）",
                self._path,
                backup_folder,
                backup_days,
            )
            return

        backup_path = backup_folder / f"{now():{BACKUP_DATE_FORMAT}}_{self._path.name}"
        try:
            backup_folder.mkdir(parents=True, exist_ok=True)
            same_backup = _find_same_backup(backup_folder, self._path)
            if same_backup is None:
                backup_path = _reserve_backup_path(backup_folder, self._path)
        except OSError as e:
            raise _backup_error(self._path, backup_path, e) from e
        if same_backup is not None:
            logger.info(
                "前回の控えから変わっていないため、バックアップを作りませんでした: %s", same_backup
            )
            _remove_expired_backups(backup_folder, self._path, backup_days, keep=same_backup)
            return
        lock_path = self._path.with_suffix(".laccdb" if self._path.suffix == ".accdb" else ".ldb")
        if lock_path.exists():
            logger.warning(
                "他の利用者が Access を開いている状態でバックアップを取りました。"
                "コピーが不完全な可能性があります: %s",
                self._path,
            )
        try:
            shutil.copy2(self._path, backup_path)
        except Exception as e:
            try:
                backup_path.unlink()
            except OSError as cleanup_error:
                logger.debug(
                    "失敗したバックアップの残骸を削除できませんでした: %s（%s）",
                    backup_path,
                    cleanup_error,
                )
            raise _backup_error(self._path, backup_path, e) from e
        logger.info("バックアップを作りました: %s", backup_path)
        # 古い控えは新しい控えができてから消す。先に消すとコピー失敗時に控えが0個になる
        _remove_expired_backups(backup_folder, self._path, backup_days, keep=backup_path)


def _remove_stale_local_copies() -> None:
    """前回までの実行で消せずに残ったローカルコピーのフォルダを片付ける。"""
    cutoff = time.time() - STALE_LOCAL_COPY_SECONDS
    temp_folder = Path(tempfile.gettempdir())
    removed_count = 0
    for folder in temp_folder.glob(f"{LOCAL_COPY_FOLDER_PREFIX}*"):
        try:
            if not folder.is_dir() or folder.stat().st_mtime > cutoff:
                continue
            shutil.rmtree(folder)
            removed_count += 1
        except OSError as e:
            # まだ Access が開いている（別の実行が使用中）などで消せないものは次回に回す
            logger.debug("残っていたローカルコピーを削除できませんでした: %s（%s）", folder, e)
    if removed_count:
        logger.info("前回までに残っていたローカルコピーを%d件削除しました。", removed_count)


def _reserve_backup_path(folder: Path, source: Path) -> Path:
    filename = f"{now():{BACKUP_DATE_FORMAT}}_{source.name}"
    sequence = 2
    candidate = folder / filename
    while True:
        try:
            # "xb" は既存ファイルがあると失敗する。空ファイルを作って名前を先に押さえる。
            with candidate.open("xb"):
                pass
            return candidate
        except FileExistsError:
            candidate = folder / f"{Path(filename).stem}_{sequence}{source.suffix}"
            sequence += 1


def _backup_filename_pattern(source: Path) -> re.Pattern[str]:
    """控えのファイル名（先頭が作った日時）に一致する正規表現。日時を1番目のグループで取る。"""
    return re.compile(
        rf"^(\d{{8}}_\d{{6}})_{re.escape(source.stem)}(?:_\d+)?{re.escape(source.suffix)}$"
    )


def _find_same_backup(folder: Path, source: Path) -> Path | None:
    # copy2 は更新日時を引き継ぐので、控えを作ってから元 DB が更新されていなければ
    # サイズも更新日時も一致する。中身の比較はネットワーク越しに DB を読み直すため行わない
    source_stat = source.stat()
    filename_pattern = _backup_filename_pattern(source)
    for backup_path in folder.iterdir():
        if not filename_pattern.fullmatch(backup_path.name):
            continue
        backup_stat = backup_path.stat()
        if (
            backup_stat.st_size == source_stat.st_size
            and backup_stat.st_mtime_ns == source_stat.st_mtime_ns
        ):
            return backup_path
    return None


def _remove_expired_backups(
    folder: Path, source: Path, backup_days: int, keep: Path | None = None
) -> None:
    # 控えを作った日時はファイル名で判断する。copy2 は元 DB の更新日時を引き継ぐため、
    # 更新日時で判断すると、しばらく更新されていない DB の控えが作った直後に消える
    cutoff = (now() - timedelta(days=backup_days)).replace(tzinfo=None)
    filename_pattern = _backup_filename_pattern(source)
    try:
        backup_paths = list(folder.iterdir())
    except OSError as e:
        logger.debug("バックアップフォルダを確認できませんでした: %s（%s）", folder, e)
        return
    removed_count = 0
    for backup_path in backup_paths:
        match = filename_pattern.fullmatch(backup_path.name)
        if match is None or backup_path == keep:
            continue
        try:
            # ファイル名はローカル時刻で、タイムゾーンを持たない
            backed_up_at = datetime.strptime(match.group(1), BACKUP_DATE_FORMAT)  # noqa: DTZ007
        except ValueError:
            continue
        if backed_up_at > cutoff:
            continue
        try:
            backup_path.unlink()
            removed_count += 1
        except OSError as e:
            logger.debug("期限切れバックアップを削除できませんでした: %s（%s）", backup_path, e)
    if removed_count:
        logger.info(
            "バックアップを%d日分残す設定に従い、期限切れの控えを%d件削除しました。",
            backup_days,
            removed_count,
        )


# ── AccessError の文言ヘルパー ───────────────────────────────────────────
# 呼び出し側が型で分ける必要が無い Access 由来エラーは、すべて ``AccessError``
# を直接送出して具体的な状況をメッセージで伝える。


def _local_copy_error(path: Path | str, detail: Exception) -> AccessError:
    """Access ファイルを一時フォルダへコピーできないときの ``AccessError``。"""
    return AccessError(
        f"Access ファイルをローカルにコピーできませんでした: {path}\n"
        "ファイルがほかの処理で使用中でないか、読み取り権限があるか、"
        f"一時フォルダに空き容量があるかを確認してください。（詳細: {detail}）"
    )


def _backup_error(path: Path | str, backup_path: Path | str, detail: Exception) -> AccessError:
    """元 DB を開く前のバックアップに失敗したときの ``AccessError``。"""
    return AccessError(
        f"Access ファイルをバックアップできませんでした: {path}\n"
        f"保存先: {backup_path}\n"
        "更新を中止しました。読み取り権限・保存先の空き容量・書き込み権限を"
        "確認してください。共有フォルダに書き込めない場合は、backup_dir で"
        f"書き込み可能なローカルフォルダを指定してください。（詳細: {detail}）"
    )


def _routine_error(name: str, kind: str, detail: Exception) -> AccessError:
    """Access マクロまたは VBA の実行に失敗したときの ``AccessError``。"""
    return AccessError(
        f"Access {kind}の実行に失敗しました: {name}\n"
        f"名前と内容を確認してください。（詳細: {detail}）"
    )


def _source_not_found_error(name: str, sources: list[str]) -> AccessError:
    """テーブルまたはクエリが見つからないときの ``AccessError``。"""
    return AccessError(
        f"Access のテーブルまたはクエリが見つかりません: {name}  "
        f"存在するテーブル／クエリ: {sources}"
    )


def _temp_var_name_error(name: object) -> AccessError:
    """TempVars の名前が空でない str でないときの ``AccessError``。"""
    return AccessError(
        f"Access の TempVars の名前が空でない str ではありません: {name!r}\n"
        "対処: 名前は空でない文字列（例: 「開始日」）を指定してください。"
    )


def _temp_var_value_error(name: str, type_name: str) -> AccessError:
    """TempVars に渡せない型の値だったときの ``AccessError``。

    値そのものは顧客情報になりうるので載せない（型だけを伝える）。
    """
    return AccessError(
        f"Access の TempVars に渡せない値です: 名前={name} 型={type_name}\n"
        "対処: str / int / float / bool / date / datetime を渡してください。"
        "Access の TempVars は null も配列も持てないので None は渡せません。"
    )


def _temp_vars_error(name: str, detail: Exception) -> AccessError:
    """``TempVars.Add()`` が Access 由来の例外を返したときの ``AccessError``。

    COM のメッセージには値そのものが含まれることがあるため、文言は載せず
    例外の型の名前だけを出す（元の例外は ``__cause__`` で残る）。
    """
    return AccessError(
        f"Access の TempVars を設定できませんでした: {name}（{type(detail).__name__}）\n"
        "対処: 名前が空でないこと、設定数が Access の上限（255 個）を超えていないかを"
        "確認してください。"
    )


def _checked_temp_var(name: object, value: object) -> tuple[str, TempVarValue]:
    """TempVars へ渡す名前と値へ変換する。渡せないものは ``AccessError`` で止める。"""
    if not isinstance(name, str) or not name:
        raise _temp_var_name_error(name)
    # bool は int の派生で、そのまま渡せば True のまま COM に届く
    if isinstance(value, (str, int, float, datetime)):
        return name, value
    # COM は date を渡せないので、その日の 0 時の日時にして渡す
    if isinstance(value, date):
        midnight = datetime(value.year, value.month, value.day)  # noqa: DTZ001  # Access の日時は naive
        return name, midnight
    raise _temp_var_value_error(name, type(value).__name__)
