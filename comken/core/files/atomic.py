"""comken/core/files/atomic.py — 一時ファイル経由の安全な書き込み。

「途中で電源が落ちる／プロセスが落ちる／例外が出る」のいずれが起きても、
置き換え先が中途半端な状態にならないよう、**同じフォルダに一時ファイルを作り、
書き終わってから ``os.replace`` で一括入れ替え** する。``os.replace`` は
同一ボリューム上でないと使えない（別ドライブだと例外になる）ため、
一時ファイルは必ず出力先と同じフォルダに置く。
"""

import logging
import stat
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from comken.exceptions.files import FileNotWritableError

logger = logging.getLogger(__name__)

__all__ = ["atomic_write"]


@contextmanager
def atomic_write(path: str | Path) -> Iterator[Path]:
    """出力先と同じフォルダに一時ファイルを作り、ブロック終了時に置き換える。

    ブロック内で起きた例外や、置き換える前の中断（プロセス停止など）に対しては、
    **一時ファイルを片付けてから** 例外をそのまま上位へ返す。置き換え先が
    既に存在する場合は ``os.replace`` で上書きされる。

    ブロック内では **出力先ファイル（``path``）に触らない** こと。同じプロセスが
    読んでいる最中に置換が走ると、読んでいる側が半端な状態を見る可能性がある。

    **親フォルダは作らない。** 無ければそのまま失敗する。書き間違えたパスへ
    勝手にフォルダを作ると、**誰も見ない場所へ出力し続けても気づけない**
    （保存先を勝手に作らない、という Downloader の判断と同じ理由）。
    作る必要があるなら、**呼ぶ側が明示的に** `path.parent.mkdir(...)` する。

    Args:
        path: 最終的に置きたいファイルのパス。**親フォルダは存在している前提**。

    Yields:
        一時ファイルのパス。

    Raises:
        FileNotFoundError: 親フォルダが無い場合。
        FileNotWritableError: 保存先を開いている・書込権限が無いなど、
            置き換えられなかった場合（``PermissionError`` の派生クラス）。
    """
    target = Path(path)
    tmp_path = _new_temp_name(target)
    try:
        yield tmp_path
        try:
            tmp_path.replace(target)
        except PermissionError as e:
            # Excel などで保存先を開いていると、置き換えが PermissionError になる。
            # 一時ファイル名入りの生エラーは原因が分からないので、
            # 保存先と対処が書かれたメッセージに変えて利用者へ渡す。
            raise FileNotWritableError(target) from e
    except BaseException:
        try:
            _remove_temp_file(tmp_path)
        except OSError as e:
            logger.warning("一時ファイルを削除できませんでした: %s（%s）", tmp_path, e)
        raise


def _remove_temp_file(tmp_path: Path) -> None:
    """一時ファイルを消す。読み取り専用でも消せるようにしてから消す。

    ``shutil.copy2`` は元の読み取り専用をそのまま写す。Windows では
    読み取り専用のファイルは **消せない**（PermissionError）ため、
    消す前に読み取り専用の属性を外す。
    """
    if tmp_path.exists():
        clear_read_only(tmp_path)
    tmp_path.unlink(missing_ok=True)


def clear_read_only(path: Path) -> None:
    """読み取り専用の属性を外す（内部用）。

    Windows では、読み取り専用のファイルは **名前を変える（rename）ことはできる**が、
    **消す（unlink）ことはできない**。コピーしたファイルが読み取り専用のまま
    残ると、後始末（削除）でエラーになるため、削除する前にこの関数を使う。

    利用者が呼ぶものではないので ``__all__`` には入れない。

    Args:
        path: 読み取り専用の属性を外すファイルのパス。
    """
    path.chmod(stat.S_IWRITE)


def _new_temp_name(target: Path) -> Path:
    """同じフォルダに衝突しない一時ファイル名を作る。

    - 同時に走っても互いを壊さないよう、乱数を入れる
    - 先頭を ``~`` にして、利用者が ``"1001_*.csv"`` のような glob で拾わないようにする
    - 拡張子は置き換える側と揃える（呼び出し側が拡張子で分岐している場合に備える）
    """
    return target.with_name(f"~{target.stem}.{uuid.uuid4().hex}{target.suffix}")
