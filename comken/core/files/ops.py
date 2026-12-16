"""comken/core/files/ops.py — ファイルのコピー・移動、置き場所の取得、一時ファイル管理。"""

import glob
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from comken.core.files.atomic import atomic_write, clear_read_only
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
# local_copy() の一時コピーの名前の頭。Excel の作業コピーと同じ扱い（古い残りを片付ける）
LOCAL_COPY_PREFIX = "comken_copy_"
# これより古いローカルコピーは、終わった実行の残骸とみなして消す。
# 同時に動いている別の実行のコピーを消さないよう、1日空ける
STALE_LOCAL_COPY_SECONDS = 24 * 60 * 60
# Windows: 別のドライブへ移動しようとしたときのエラーコード（winerror）。
# os.replace は同一ドライブでしか使えないため、このときだけコピーへ切り替える
CROSS_DEVICE_WINERROR = 17
# atomic_write が一時ファイル名に入れる乱数（uuid4().hex = 32桁の16進）に合う glob。
# 桁数まで決めるのは、日付8桁なども16進として読めるため（~売上.20261216.csv は人のファイル）
TEMP_NAME_HEX_GLOB = "[0-9a-f]" * 32
# 旧命名（{name}.{pid}.tmp / {name}.{hex}.tmp）の間の部分。桁数は決まっていない
OLD_TEMP_NAME_PATTERN = re.compile(r"[0-9a-f]+")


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
    - 相対パスで起動した: カレントを基準に絶対パスへ直し、そのファイルがあれば
      その親フォルダを返す。無ければ ``Path.cwd()`` を返す
    - ``python -m パッケージ名`` で起動した: ``Path.cwd()`` を返す。このとき
      ``sys.argv[0]`` には、実行されたファイル（``__main__.py`` とは限らない）の
      絶対パスが入る。見分けないと、パッケージ自身のフォルダ（comken なら共有
      サーバー上）を返し、``config.ini`` や ``logs/`` をそこに探しに行ってしまう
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
        # 相対パスのまま渡されたときは、カレントを基準に直す。
        # ファイルが見つからないときは基準が決められないのでカレントを返す
        script_path = Path.cwd() / script_path
        if not script_path.is_file():
            return Path.cwd()
    if _is_started_with_module(script_path):
        # `python -m パッケージ名` で起動した。argv[0] は実行されたファイルの
        # 絶対パスなので、そのまま親を返すとパッケージの中を指してしまう
        return Path.cwd()
    try:
        return script_path.resolve().parent
    except OSError:
        # ファイルが存在しないなどで resolve できないときもフォールバック
        return Path.cwd()


def _is_started_with_module(script_path: Path) -> bool:
    """``python -m パッケージ名`` で起動したかどうかを返す。

    ``__main__`` モジュールの ``__spec__.origin``（実際に実行されたファイル）が
    ``sys.argv[0]`` と同じファイルなら、``-m`` で起動したことになる。
    ファイル名 ``__main__.py`` だけで判定すると、``python -m src.run`` のように
    ``__main__.py`` を含まない実行を見分けられない。
    """
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    origin = getattr(spec, "origin", None)
    if not origin:
        # スクリプトをそのまま実行したときは __spec__ が None になる
        return False
    return _is_same_path(Path(origin), script_path)


def _is_same_path(left: Path, right: Path) -> bool:
    """2つのパスが同じファイルを指すかどうかを返す（大文字小文字は区別しない）。"""
    try:
        return os.path.normcase(str(left.resolve())) == os.path.normcase(str(right.resolve()))
    except OSError:
        # 解決できないパスは同じファイルとは見なさない
        return False


@measure
def copy_to_local_if_large(path: str | Path, threshold_mb: float) -> tuple[Path, Path | None]:
    """ファイルサイズが閾値を超えていればローカルへコピーして、そのパスを返す。

    NAS・ネットワークドライブ上のファイルを openpyxl や win32com が開くときに
    遅い・不安定になる事があり、社内ルールで許可されていればローカルへコピーして
    安定化させる。``threshold_mb=0`` を指定すればコピーせず元のまま返す
    （社内ルールでローカルコピーが禁止されている場合のオプトアウト）。

    返り値は ``(working_path, tmp_path_or_None)``。第2要素が ``None`` 以外の
    ときは呼び出し側がローカルコピーの所有者となり、不要になったら
    ``remove_local_copy(tmp_path)`` で削除する。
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
        # 読み取り専用の元を写したままだと、後から消せない（Windows は unlink できない）
        clear_read_only(tmp_path)
    except Exception:
        try:
            if tmp_path.exists():
                clear_read_only(tmp_path)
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
    tmp_path = _new_local_copy_path(src.suffix, LOCAL_COPY_PREFIX)
    try:
        shutil.copy2(src, tmp_path)
        # 読み取り専用の元を写したままだと、後から消せない（Windows は unlink できない）
        clear_read_only(tmp_path)
        yield tmp_path
    finally:
        # 消せなかったときは remove_local_copy が警告に留める。
        # ここで例外を投げると、with の中で起きた本来のエラーを覆い隠してしまう
        remove_local_copy(tmp_path)


def _new_local_copy_path(suffix: str, prefix: str) -> Path:
    """ローカルコピー用の空ファイルを一時フォルダに作り、そのパスを返す（内部用）。

    名前は ``prefix`` で始める。消せずに残ったものを見分けて片付けられるようにするため。
    作る前に、前回までの実行で残った古いコピーを片付ける。

    利用者が呼ぶものではないので ``__all__`` には入れない。

    Args:
        suffix: コピーの拡張子（例: ``.xlsx``）。
        prefix: コピーの名前の頭（例: ``comken_excel_``）。
    """
    remove_stale_local_copies(prefix)
    # クラス側に open できる名前（パス）が必要なので、名前だけ確保してすぐ閉じる
    fd, name = tempfile.mkstemp(prefix=prefix, suffix=suffix)
    os.close(fd)
    return Path(name)


def new_excel_working_copy_path(suffix: str) -> Path:
    """Excel の作業コピーを置く空ファイルを一時フォルダに作り、そのパスを返す（内部用）。

    名前は ``comken_excel_`` で始める。消せずに残ったものを見分けて片付けられるようにするため。
    作る前に、前回までの実行で残った古い作業コピーを片付ける。

    利用者が呼ぶものではないので ``__all__`` には入れない。

    Args:
        suffix: 作業コピーの拡張子（例: ``.xlsx``）。
    """
    return _new_local_copy_path(suffix, EXCEL_WORKING_COPY_PREFIX)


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


def _is_same_file(src: Path, target: Path) -> bool:
    """src と target が同じファイルかを返す（フォルダは作らない）。"""
    return target.exists() and src.samefile(target)


def _create_target_folder(target: Path) -> None:
    """移動先・コピー先の親フォルダを作る（既にあれば何もしない）。"""
    target.parent.mkdir(parents=True, exist_ok=True)


def _check_target_name(src: Path, target: Path, operation: str) -> None:
    """移動先・コピー先が「フォルダのつもり」の指定なら止まる。

    移動先がまだ無く、移動先に拡張子が無く、元の名前には拡張子があるとき、
    フォルダ名をそのまま渡したものと考えられる
    （``move_file("report.xlsx", "出力")`` のような指定）。
    黙って進めると「出力」という名前のファイルができ、
    2つ目からは前のファイルを上書きしてしまう。

    Raises:
        FileNotFoundError: フォルダのつもりで指定されたとき。
    """
    if target.exists():
        return
    if target.suffix:
        return
    if not src.suffix:
        return
    raise FileNotFoundError(
        f"{operation}先のフォルダが見つかりません: {target}\n"
        f"{operation}元の「{src.name}」には拡張子が、{operation}先の「{target.name}」にはありません。\n"
        f"フォルダのつもりなら、先にフォルダを作ってください。"
        f"ファイルとして扱うなら、拡張子まで含めたファイル名を指定してください。"
    )


def _is_case_only_name_change(src: Path, target: Path) -> bool:
    """同じフォルダの中で、大文字小文字だけが違う名前への変更かを返す。

    Windows は大文字小文字を区別しないので、「売上.csv」→「売上.CSV」は
    同じファイルとして扱われる。そのままでは名前が変わらないため、
    この場合は実際に名前を変える。
    """
    if src.name == target.name:
        return False
    if src.name.lower() != target.name.lower():
        return False
    try:
        return src.parent.samefile(target.parent)
    except OSError:
        return False


@measure
def move_file(src: str | Path, dst: str | Path) -> Path:
    """ファイルを移動する。

    shutil.move の分かりにくい点をなくしたラッパー:
        - dst が既存フォルダなら、その中に同名で移動する
        - それ以外はファイルパスとして扱う（親フォルダがなければ自動作成する）。
          元に拡張子があるのに dst に無ければ、フォルダの作り忘れとみて止める
        - 移動先に同名ファイルがあれば上書きする

    別ドライブ（例: C:\\ → D:\\）へ移動するときは、Windows の制約で
    ``os.replace`` が使えない（winerror 17）。このときだけ、コピーしてから
    元を消す手順に切り替える。コピー元のファイルを開いている場合は、
    コピーも始まらずに止まる（開いているファイルは消せないため）。

    Args:
        src: 移動するファイルのパス。
        dst: 移動先（フォルダ、またはファイルパス）。

    Returns:
        移動後のファイルパス。

    Raises:
        FileNotFoundError: 移動元が無い、または移動先がフォルダのつもりで
            指定された場合。
    """
    src = Path(src)
    dst = Path(dst)
    target = _resolve_target(src, dst)
    _check_target_name(src, target, "移動")
    if is_dry_run():
        dry_run_log("ファイルを移動: %s → %s", src, target)
        return target
    # 前の処理が作るはずのファイルは dry-run では存在しないので、確かめるのは本番だけにする
    if not src.exists():
        raise FileNotFoundError(f"移動するファイルが見つかりません: {src}")
    _create_target_folder(target)
    if _is_same_file(src, target):
        if _is_case_only_name_change(src, target):
            # Windows は大文字小文字を区別しないので、名前を変えておく
            src.replace(target)
        return target
    try:
        src.replace(target)
    except OSError as e:
        if getattr(e, "winerror", None) != CROSS_DEVICE_WINERROR:
            # 別ドライブ以外の失敗（開いている・権限が無いなど）はそのまま出す
            raise
        _move_by_copy(src, target)
    return target


def _move_by_copy(src: Path, target: Path) -> None:
    """別ドライブへの移動（コピーしてから元を消す）。

    元が使用中のときは、Windows がその前の ``replace`` を「使用中」（winerror 32）で
    止めるので、ここへは来ない。
    """
    # 一時ファイルへ書いてから置き換える。途中で切れても前の内容が残る
    with atomic_write(target) as tmp_path:
        shutil.copy2(src, tmp_path)
    # 読み取り専用の元は消せない（Windows）ので、属性を外してから消す
    clear_read_only(src)
    src.unlink()


@measure
def copy_file(src: str | Path, dst: str | Path) -> Path:
    """ファイルをコピーする（更新日時は保ち、読み取り専用は引き継がない）。

    ルールは move_file と同じ:
        - dst が既存フォルダなら、その中に同名でコピーする
        - それ以外はファイルパスとして扱う（親フォルダがなければ自動作成する）。
          元に拡張子があるのに dst に無ければ、フォルダの作り忘れとみて止める
        - コピー先に同名ファイルがあれば上書きする

    コピー先には一時ファイルへ書いてから置き換える。途中で切れても、
    前の中身が残る。

    Args:
        src: コピーするファイルのパス。
        dst: コピー先（フォルダ、またはファイルパス）。

    Returns:
        コピー後のファイルパス。

    Raises:
        FileNotFoundError: コピー元が無い、またはコピー先がフォルダのつもりで
            指定された場合。
    """
    src = Path(src)
    dst = Path(dst)
    target = _resolve_target(src, dst)
    _check_target_name(src, target, "コピー")
    if is_dry_run():
        dry_run_log("ファイルをコピー: %s → %s", src, target)
        return target
    if not src.exists():
        raise FileNotFoundError(f"コピーするファイルが見つかりません: {src}")
    _create_target_folder(target)
    if _is_same_file(src, target):
        return target
    # 一時ファイルへ書いてから置き換える。途中で切れても前の内容が残る
    with atomic_write(target) as tmp_path:
        shutil.copy2(src, tmp_path)
        # 読み取り専用まで写すと、次に配るとき自分で置き換えられない
        clear_read_only(tmp_path)
    return target


@measure
def delete_file(path: str | Path, missing_ok: bool = False) -> None:
    """ファイルを削除する。dry-run ではログを出してスキップする。

    削除は不可逆なので、削除したファイルのパスを INFO ログに残す。
    dry-run のときもログだけ出して、実際には消さない。
    ``missing_ok=True`` で対象が無かったときは、「削除しました」とは書かず、
    削除するファイルが無かったことを INFO ログに残す。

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
    existed = path.exists()
    path.unlink(missing_ok=missing_ok)
    if existed:
        logger.info("ファイルを削除しました: %s", path)
    else:
        logger.info("削除するファイルは見つかりませんでした（既に消えていました）: %s", path)


def delete_files(paths: Iterable[str | Path], missing_ok: bool = True) -> None:
    """複数のファイルをまとめて削除する。1件目で失敗しても残りは削除する。

    各ファイルは ``delete_file()`` に委譲するため、dry-run 対応（ログを出して
    スキップ・dry-run 外で実際に削除）と、「何を消したか」の INFO ログがそのまま効く。

    削除できなかったファイルはあきらめずに全部試したうえで、``FileDeletionError`` に
    まとめて乗せて返す。呼び出し側が「消せたものは消したい」場面で使われる想定。
    1件目で例外を投げて止まると、消せたはずの別ファイルまで消さずに終わってしまう。

    ``missing_ok=False`` でファイルが無い場合も、1件目で止めずに残りを全部試す。
    全部試したうえで、消せなかったもの（権限が無いなど）があれば ``FileDeletionError``、
    なければ最初の ``FileNotFoundError`` を上げる。

    Args:
        paths: 削除対象ファイルのパス（Iterable。str / Path 混在可）。
            **1つだけ渡すときはリストにする**（文字列を1つ渡すと、
            1文字ずつのパスとして扱ってしまうため）。
        missing_ok: True（既定）なら対象が存在しない場合は失敗扱いにしない。

    Raises:
        TypeError: パスが1つだけ渡された場合。
        FileDeletionError: 1件以上のファイルを削除できなかった場合。
            残ったパスは ``.remaining`` で読める。
        FileNotFoundError: missing_ok が False で、対象ファイルが無い場合
            （消せなかったものがあれば、その方を先に報告する）。
    """
    if isinstance(paths, (str, Path)):
        raise TypeError(
            "delete_files() にはパスのリストを渡してください。"
            f"1つだけ消すなら delete_file() を使ってください（渡された値: {paths}）"
        )
    remaining: list[Path] = []
    first_not_found: FileNotFoundError | None = None
    for path in paths:
        try:
            delete_file(path, missing_ok=missing_ok)
        except FileNotFoundError as e:
            # missing_ok=False & 対象無し は想定外（呼び出し側が「確実に存在する」と
            # 表明したのに無いケース）。権限・排他と区別するため最後にまとめて出す。
            # 先に止めてしまうと、残りのファイルを消さずに終わってしまう
            logger.error("ファイルを削除できませんでした（ファイルが見つかりません）: %s", path)
            if first_not_found is None:
                first_not_found = e
        except OSError as e:
            # ERROR ログは1件ずつ残し、最後にまとめて例外で報告する。
            # 1件目で例外を上げて残りを失うと、利用者がファイル単位の追跡をできなくなる
            logger.error("ファイルを削除できませんでした: %s (%s)", path, e)
            remaining.append(Path(path))
    if remaining:
        raise FileDeletionError(remaining)
    if first_not_found is not None:
        raise first_not_found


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
    # ``atomic_write`` は ``~{stem}.{32桁の16進}{suffix}`` で一時ファイルを作る。
    # 名前に ``[`` ``]`` があっても文字として探すため、glob.escape を通す。
    pattern = f"~{glob.escape(target.stem)}.{TEMP_NAME_HEX_GLOB}{glob.escape(target.suffix)}"
    for tmp in target.parent.glob(pattern):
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
    for tmp in target.parent.glob(f"{glob.escape(target.name)}.*.tmp"):
        middle = tmp.name[len(target.name) + 1 : -len(".tmp")]
        if not OLD_TEMP_NAME_PATTERN.fullmatch(middle):
            # プロセスIDでもハッシュでもない（人のファイル）
            continue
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
