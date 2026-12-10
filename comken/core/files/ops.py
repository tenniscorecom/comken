"""comken/core/files/ops.py — ファイルのコピー・移動、置き場所の取得、一時ファイル管理。"""

import logging
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from comken.core.text import strip_wrapping_quotes
from comken.core.timer import measure
from comken.core.wait import wait_until
from comken.exceptions import FileDeletionError
from comken.runtime import dry_run_log, is_dry_run

logger = logging.getLogger(__name__)

# Quit() のあと Excel / Access のプロセスが終わってファイルを手放すまで待つ秒数。
# 手放す前に消すと「別のプロセスが使用中です」で失敗する
LOCAL_COPY_RELEASE_TIMEOUT_SECONDS = 10.0
LOCAL_COPY_RELEASE_INTERVAL_SECONDS = 0.5
# Excel の作業コピーの名前の頭。消せずに残ったものを、comken のものと見分けて片付けるため
EXCEL_WORKING_COPY_PREFIX = "comken_excel_"
# これより古いローカルコピーは、終わった実行の残骸とみなして消す。
# 同時に動いている別の実行のコピーを消さないよう、1日空ける
STALE_LOCAL_COPY_SECONDS = 24 * 60 * 60


def project_dir() -> Path:
    """実行したスクリプトが置かれているフォルダを返す。

    `python main.py` で動かしたときの `main.py` の場所、つまりプロジェクトの
    ルートを指す。`src/run.py` のような下の階層から呼んでも同じ場所を返す。

    利用側で `Path(__file__).parent` と書かなくて済むようにするためのもの。
    あの書き方はファイルを別の階層へ移した瞬間に指す先が変わるが、
    こちらは呼ぶ場所を選ばない。

    入力元・出力先は config.ini に書くのが基本なので、これが要るのは
    **プロジェクトに同梱したファイルを読む**ような場面に限られる。

    社内 RPA 基盤は `C:\\` など別の場所をカレントにして
    `python <絶対パス>\\main.py` と呼ぶ。**カレントではなくスクリプトの場所**を
    返すのはそのためで、config.ini・state.ini・logs/ もこれを基準にしている。

    ``sys.argv[0]`` が想定外の値になるケースのフォールバック:
    - ``sys.argv[0] == ""`` : 対話実行（REPL）。``Path.cwd()`` を返す
    - ``python -m パッケージ名`` で起動した: ``Path.cwd()`` を返す。このとき
      ``sys.argv[0]`` には、そのパッケージの ``__main__.py`` の絶対パスが入る
      （``-m`` のときの ``__main__.__spec__`` が ``None`` でないことで見分ける）。
      見分けないと、パッケージ自身のフォルダ（comken なら共有サーバー上）を返し、
      ``config.ini`` や ``logs/`` をそこに探しに行ってしまう
    - ``sys.argv[0]`` が解決できない: ``Path.cwd()`` を返す

    Returns:
        実行スクリプトのあるフォルダ。**想定外のときは ``Path.cwd()`` に
        フォールバック**して例外で止まらないようにする（state.ini / logs/
        の置き場所が「現在の作業フォルダ」になる）。
    """
    argv0 = sys.argv[0] if sys.argv and sys.argv[0] else ""
    if not argv0:
        # 対話実行（REPL）は sys.argv が空
        return Path.cwd()
    script_path = Path(argv0)
    if not script_path.is_absolute():
        # 相対パスのまま渡されたときは、どこを基準にするか決められないのでカレントにする
        return Path.cwd()
    if script_path.name == "__main__.py" and getattr(sys.modules.get("__main__"), "__spec__", None):
        # `python -m パッケージ名` で起動した。argv[0] はそのパッケージの __main__.py の
        # 絶対パスなので、そのまま親を返すとパッケージの中を指してしまう
        return Path.cwd()
    try:
        return script_path.resolve().parent
    except OSError:
        # ファイルが存在しないなどで resolve できないときもフォールバック
        return Path.cwd()


@measure
def copy_to_local_if_large(path: str | Path, threshold_mb: float) -> tuple[Path, Path | None]:
    """ファイルサイズが閾値を超えていればローカルへコピーして、そのパスを返す。

    NAS・ネットワークドライブ上のファイルを openpyxl や win32com が開くときに
    遅い・不安定になる事があり、社内ルールで許可されていればローカルへコピーして
    安定化させる。``threshold_mb=0`` を指定すればコピーせず元のまま返す
    （社内ルールでローカルコピーが禁止されている場合のオプトアウト）。

    返り値は ``(working_path, tmp_path_or_None)``。第2要素が ``None`` 以外の
    ときは呼び出し側がローカルコピーの所有者となり、不要になったら
    ``tmp_path.unlink(missing_ok=True)`` で削除する。
    ``local_copy`` のような ``with`` ブロックでの自動削除はしない
    （openpyxl / win32com は ``close()`` までパスを保持する必要があるため、
    スコープがクラス側に寄る）。

    この関数は ``comken.core.files`` の **公開窓口** には入れない
    （``comken.core.files.ops`` から直接 import する内部関数）。
    利用者が直接呼ぶことは想定せず、Excel / ExcelCOMHandler などクラス側の
    自動コピールーチンが使う。``__all__`` には入れていない。

    Args:
        path: 元のファイルパス。
        threshold_mb: この値（MB）を**超える**ファイルはコピーする。
                      0 を指定するとコピーしない。
                      ``local_copy=True`` の強制コピー経路は内部で ``-1`` を渡す
                      （``stat().st_size <= 負の MB`` は常に False になり、
                      必ずコピー側に分岐する）。

    Returns:
        (working_path, tmp_path_or_None) のタプル。
        コピーしたときは ``(ローカルコピーへのPath, そのPath)``、
        コピーしなかったときは ``(元のパス, None)``。
    """
    src = Path(path)
    if not threshold_mb:
        return src, None
    if src.stat().st_size <= threshold_mb * 1024 * 1024:
        return src, None
    tmp_path = new_excel_working_copy_path(src.suffix)
    try:
        shutil.copy2(src, tmp_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            logger.debug(
                "コピー失敗後の一時ファイルを削除できませんでした: %s", tmp_path, exc_info=True
            )
        raise
    return tmp_path, tmp_path


@contextmanager
def local_copy(path: str | Path) -> Iterator[Path]:
    """ネットワーク上のファイルをローカルにコピーし、処理後に自動削除する。

    NAS やネットワークドライブ上の大きなファイルを直接開くと遅い場合や、
    win32com（Excel COM）でネットワークファイルが不安定な場合に使う。

    テンポラリファイルの保存先: C:\\Users\\<ユーザー名>\\AppData\\Local\\Temp\\
    with ブロックを抜けると自動削除される（例外が発生した場合も削除される）。
    Args:
        path: コピー元のファイルパス（ネットワークパス・UNCパス・マップドドライブ）。

    Yields:
        ローカルのテンポラリファイルパス（Path）。
    """
    src = Path(path)
    # NOTE: 呼び出し側がパスから開くため、名前を確保して即座に閉じる。
    tmp = tempfile.NamedTemporaryFile(suffix=src.suffix, delete=False)  # noqa: SIM115 — withで包むと閉じた瞬間に削除されるため使わない
    tmp_path = Path(tmp.name)
    tmp.close()
    try:
        shutil.copy2(src, tmp_path)
        yield tmp_path
    finally:
        tmp_path.unlink(missing_ok=True)


def new_excel_working_copy_path(suffix: str) -> Path:
    """Excel の作業コピーを置く空ファイルを一時フォルダに作り、そのパスを返す（内部用）。

    名前は ``comken_excel_`` で始める。消せずに残ったものを見分けて片付けられるようにするため。
    作る前に、前回までの実行で残った古い作業コピーを片付ける。

    利用者が呼ぶものではないので ``__all__`` には入れない。

    Args:
        suffix: 作業コピーの拡張子（例: ``.xlsx``）。
    """
    remove_stale_local_copies(EXCEL_WORKING_COPY_PREFIX)
    # クラス側に open できる名前（パス）が必要なので、名前だけ確保してすぐ閉じる
    fd, name = tempfile.mkstemp(prefix=EXCEL_WORKING_COPY_PREFIX, suffix=suffix)
    os.close(fd)
    return Path(name)


def remove_stale_local_copies(prefix: str) -> None:
    """前回までの実行で消せずに残ったローカルコピー（ファイルかフォルダ）を片付ける（内部用）。

    一時フォルダの中で ``prefix`` で始まり、作ってから ``STALE_LOCAL_COPY_SECONDS`` より
    たったものだけ消す。まだ使われていて消せないものは、次の機会に回す。

    利用者が呼ぶものではないので ``__all__`` には入れない。

    Args:
        prefix: 片付けるローカルコピーの名前の頭（例: ``comken_excel_``）。
    """
    cutoff = time.time() - STALE_LOCAL_COPY_SECONDS
    removed_count = 0
    for stale_path in Path(tempfile.gettempdir()).glob(f"{prefix}*"):
        try:
            # 更新日時では判断しない。copy2 は元ファイルの更新日時を引き継ぐので、
            # 作ったばかりの（別の実行が使っている）作業コピーまで古く見えてしまう
            if stale_path.stat().st_birthtime > cutoff:
                continue
            if stale_path.is_dir():
                shutil.rmtree(stale_path)
            else:
                stale_path.unlink()
            removed_count += 1
        except OSError as e:
            # 別の実行がまだ開いているなどで消せないものは次回に回す
            logger.debug("残っていたローカルコピーを削除できませんでした: %s（%s）", stale_path, e)
    if removed_count:
        logger.info("前回までに残っていたローカルコピーを%d件削除しました。", removed_count)


def remove_local_copy(path: Path) -> bool:
    """ローカルコピー（ファイルかフォルダ）を、Office が手放すのを待ってから消す（内部用）。

    ``Quit()`` を呼んでも Excel / Access のプロセスはすぐには終わらず、しばらく
    コピーをつかんだままになる。すぐ消そうとすると「別のプロセスが使用中です」
    （WinError 32）で失敗するので、消せるまで少しずつ間を空けてやり直す。

    待っても消せなければ WARNING を出して ``False`` を返し、例外にはしない。
    消すのは一時フォルダのコピーだけで、本来の処理も元ファイルも終わっているため。
    例外にすると、``with`` の中で起きた本来のエラーまで覆い隠してしまう。

    利用者が呼ぶものではないので ``__all__`` には入れない。

    Args:
        path: 消すローカルコピー（ファイル、またはコピーを入れたフォルダ）。

    Returns:
        消せた（もともと無かった場合を含む）なら ``True``。
    """

    def try_remove() -> bool:
        """1回だけ消してみて、消せたかを返す。"""
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            return False
        return True

    if wait_until(
        try_remove,
        timeout=LOCAL_COPY_RELEASE_TIMEOUT_SECONDS,
        interval=LOCAL_COPY_RELEASE_INTERVAL_SECONDS,
    ):
        return True
    logger.warning(
        "ローカルコピーを削除できませんでした（%s秒待ってもほかのプロセスが使用中）: %s  "
        "処理の結果には影響しません。残ったものは一時フォルダのコピーなので、消して構いません。",
        LOCAL_COPY_RELEASE_TIMEOUT_SECONDS,
        path,
    )
    return False


def _resolve_target(src: Path, dst: Path) -> Path:
    """dst が既存フォルダなら src と同名を、それ以外は dst そのものを対象パスとする。"""
    return dst / src.name if dst.is_dir() else dst


def _is_same_existing_file(src: Path, target: Path) -> bool:
    """target の親フォルダを作成した上で、src と target が同一ファイルかを返す。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    return target.exists() and src.samefile(target)


@measure
def move_file(src: str | Path, dst: str | Path) -> Path:
    """ファイルを移動する。

    shutil.move の分かりにくい点をなくしたラッパー:
        - dst が既存フォルダなら、その中に同名で移動する
        - それ以外はファイルパスとして扱う（親フォルダがなければ自動作成する）
        - 移動先に同名ファイルがあれば上書きする
    Args:
        src: 移動するファイルのパス。
        dst: 移動先（フォルダ、またはファイルパス）。

    Returns:
        移動後のファイルパス。
    """
    src = Path(src)
    dst = Path(dst)
    target = _resolve_target(src, dst)
    if is_dry_run():
        dry_run_log("ファイルを移動: %s → %s", src, target)
        return target
    if _is_same_existing_file(src, target):
        return target
    try:
        src.replace(target)
    except OSError:
        # os.replace は同一ドライブ内で使うため、移動先と同じフォルダに一時ファイルを作る。
        # NOTE: shutil.copy2 で書くため、一時ファイル名を確保して即座に閉じる。
        tmp = tempfile.NamedTemporaryFile(  # noqa: SIM115 — withで包むと閉じた瞬間に削除されるため使わない
            dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False
        )
        tmp_path = Path(tmp.name)
        tmp.close()
        try:
            shutil.copy2(src, tmp_path)
            tmp_path.replace(target)
            src.unlink()
        finally:
            tmp_path.unlink(missing_ok=True)
    return target


@measure
def copy_file(src: str | Path, dst: str | Path) -> Path:
    """ファイルをコピーする（更新日時などの属性も保持する）。

    ルールは move_file と同じ:
        - dst が既存フォルダなら、その中に同名でコピーする
        - それ以外はファイルパスとして扱う（親フォルダがなければ自動作成する）
        - コピー先に同名ファイルがあれば上書きする

    Args:
        src: コピーするファイルのパス。
        dst: コピー先（フォルダ、またはファイルパス）。

    Returns:
        コピー後のファイルパス。
    """
    src = Path(src)
    dst = Path(dst)
    target = _resolve_target(src, dst)
    if is_dry_run():
        dry_run_log("ファイルをコピー: %s → %s", src, target)
        return target
    if _is_same_existing_file(src, target):
        return target
    shutil.copy2(src, target)
    return target


@measure
def delete_file(path: str | Path, missing_ok: bool = False) -> None:
    """ファイルを削除する。dry-run ではログを出してスキップする。

    削除は不可逆なので、削除したファイルのパスを INFO ログに残す。
    dry-run のときもログだけ出して、実際には消さない。

    Args:
        path: 削除するファイルのパス。
        missing_ok: True なら対象ファイルが存在しなくても例外を送出しない。

    Raises:
        FileNotFoundError: ファイルが存在せず missing_ok が False の場合。
    """
    path = Path(path)
    if is_dry_run():
        dry_run_log("ファイルを削除: %s", path)
        return
    # NOTE: ファイル削除は不可逆なので、何を消したかは INFO で残す
    path.unlink(missing_ok=missing_ok)
    logger.info("ファイルを削除しました: %s", path)


def delete_files(paths: Iterable[str | Path], missing_ok: bool = True) -> None:
    """複数のファイルをまとめて削除する。1件目で失敗しても残りは削除する。

    各ファイルは ``delete_file()`` に委譲するため、dry-run 対応（ログを出して
    スキップ・dry-run 外で実際に削除）と、「何を消したか」の INFO ログがそのまま効く。

    削除できなかったファイルはあきらめずに全部試したうえで、``FileDeletionError`` に
    まとめて乗せて返す。呼び出し側が「消せたものは消したい」場面で使われる想定。
    1件目で例外を投げて止まると、消せたはずの別ファイルまで消さずに終わってしまう。

    Args:
        paths: 削除対象ファイルのパス（Iterable。str / Path 混在可）。
        missing_ok: True（既定）なら対象が存在しない場合は失敗扱いにしない。

    Raises:
        FileDeletionError: 1件以上のファイルを削除できなかった場合。
            残ったパスは ``.remaining`` で読める。
    """
    remaining: list[Path] = []
    for path in paths:
        try:
            delete_file(path, missing_ok=missing_ok)
        except FileNotFoundError:
            # missing_ok=False & 対象無し は想定外（呼び出し側が「確実に存在する」と
            # 表明したのに無いケース）。権限・排他と区別するためそのまま伝播する。
            # remaining に混ぜて返すのは利用者から見ると原因が分からなくなる
            raise
        except OSError as e:
            # ERROR ログは1件ずつ残し、最後にまとめて例外で報告する。
            # 1件目で例外を上げて残りを失うと、利用者がファイル単位の追跡をできなくなる
            logger.error("ファイルを削除できませんでした: %s (%s)", path, e)
            remaining.append(Path(path))
    if remaining:
        raise FileDeletionError(remaining)


def cleanup_stale_tmp(target: str | Path, max_age_seconds: float = 3600) -> None:
    """アトミック書き込みで残った一時ファイルの残骸を削除する（ライブラリ内部用）。

    利用者が呼ぶものではないので `__all__` には入れない。ただし `_` も付けない。
    アトミック書き込みをする側（state / config のスタブ / 認証情報の保存）から
    モジュールを跨いで呼ばれるためで、`_` は「同じモジュールの中だけ」の印だから。

    アトミック書き込み（一時ファイル + os.replace）は、置換直前にプロセスが
    強制終了すると ``atomic_write`` の命名規則（先頭が ``~``）の一時ファイルが
    残ることがある。次回の書き込み時にこれを呼んで、古い残骸だけ片付ける。

    max_age_seconds より新しいものは、並行実行中の別プロセスが
    書き込み中の可能性があるため消さない（一時ファイルの寿命はミリ秒単位なので、
    1時間残っていれば確実にクラッシュの残骸）。

    Args:
        target: アトミック書き込みの対象ファイル（例: src/config.pyi）。
        max_age_seconds: これより古い一時ファイルだけ削除する（デフォルト: 1時間）。
    """
    target = Path(target)
    # NOTE: ファイルの st_mtime と同じ基準で比較するため time.time() を使う。
    now = time.time()
    # ``atomic_write`` は ``~{stem}.{hex}{suffix}`` で一時ファイルを作るので、
    # 残骸も同じ名前になる。 先頭の ``~`` と拡張子で挟む形に揃える。
    for tmp in target.parent.glob(f"~{target.stem}.*{target.suffix}"):
        try:
            if now - tmp.stat().st_mtime > max_age_seconds:
                tmp.unlink()
        except OSError:
            logger.debug("一時ファイルを削除できませんでした: %s", tmp, exc_info=True)

    # NOTE: ``atomic_write`` 統一前（旧 ``_write_stub_atomic`` / ``_save_all``）の
    # 命名規則 ``{name}.{pid}.tmp`` / ``{name}.{hex}.tmp`` の残骸を拾う。
    # どちらも ``target.name + .*.tmp`` で拾える。 既に配布済みの環境に残っている
    # 可能性があり、 新規コードは ``atomic_write`` を使うので残骸が無くなり次第
    # この glob は実質的に何も拾わなくなる（= 安全に削除できる目安になる）。
    for tmp in target.parent.glob(f"{target.name}.*.tmp"):
        try:
            if now - tmp.stat().st_mtime > max_age_seconds:
                tmp.unlink()
        except OSError:
            logger.debug("一時ファイルを削除できませんでした: %s", tmp, exc_info=True)


def to_path(value: str | Path) -> Path:
    """文字列なら引用符を外してから ``Path`` にする（内部用）。

    Windows の「パスのコピー」は ``"C:\\作業\\data.csv"`` のように引用符付きで
    貼り付けられる。引用符のまま ``Path`` にすると、存在しない場所を指す。
    ``Path`` で渡されたものは触らない（引用符は値の一部なので）。

    この関数は ``comken.core.files`` の **公開窓口** には入れない
    （``comken.core.files.ops`` から直接 import する内部関数）。
    利用者が直接呼ぶことは想定せず、CSV / Excel / FileBase の
    パス正規化で使う。
    """
    if isinstance(value, str):
        return Path(strip_wrapping_quotes(value))
    return Path(value)
