"""comken/core/files/archive.py — zip 圧縮・展開ユーティリティ

標準ライブラリのみで動く。Windows のエクスプローラーで作られた zip
（日本語ファイル名が cp932 で入っている）も文字化けせずに展開できる。
"""

import logging
import zipfile
from collections.abc import Sequence
from pathlib import Path

from comken.core.encoding import CP932
from comken.core.files.atomic import atomic_write
from comken.core.timer import measure
from comken.runtime import dry_run_log, is_dry_run

logger = logging.getLogger(__name__)


@measure
def zip_folder(folder: str | Path, dst: str | Path | None = None) -> Path:
    """フォルダの中身をまるごと zip に圧縮する（サブフォルダも含む）。

    Args:
        folder: 圧縮するフォルダ。
        dst: 出力する zip のパス。省略するとフォルダの隣に「フォルダ名.zip」。
             親フォルダがなければ自動作成される。

    Returns:
        作成した zip のパス。

    Raises:
        FileNotFoundError: folder が存在しない場合。
        FileExistsError: dst がすでにある場合（上書きしない）。

    dry-run では検査だけして zip は作らず、作るはずだったパスをログに出す。
    """
    folder = Path(folder)
    if not folder.is_dir():
        logger.debug("zip_folder 失敗: フォルダが存在しません: %s", folder)
        raise FileNotFoundError(f"フォルダが見つかりません: {folder}")
    # 出力先を省略したときは、フォルダの隣に「フォルダ名.zip」を置く。
    dst = Path(dst) if dst else folder.parent / f"{folder.name}.zip"
    # すでにある zip は上書きしない（上書きすると前の中身が消えて戻せないため）。
    _ensure_zip_absent(dst)
    if is_dry_run():
        # 検査は済ませてから分岐する（本番で落ちることを試運転で見つけるため）
        dry_run_log("フォルダを zip にまとめる: %s → %s", folder, dst)
        return dst
    # 出力先の親フォルダはここで用意する。atomic_write は勝手に作らない
    dst.parent.mkdir(parents=True, exist_ok=True)
    logger.debug("zip_folder 開始: src=%s, dst=%s", folder, dst)

    # 一時ファイルへ書き、完成してから出力先へ置き換える。
    # 途中で失敗しても、壊れた zip がそのまま残ることはない。
    added = 0
    with (
        atomic_write(dst) as tmp,
        zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf,
    ):
        for path in sorted(folder.rglob("*")):
            # 圧縮対象はフォルダの中のファイルだけ。
            # 出力先と一時ファイルは入れない（出力先がフォルダの中にあると、
            # 書きかけの zip 自身を圧縮してしまう）。
            if (
                path.is_file()
                and path.resolve() != dst.resolve()
                and path.resolve() != tmp.resolve()
            ):
                # zip 内のパスはフォルダからの相対にする（フォルダ名は付けない）。
                zf.write(path, path.relative_to(folder))
                added += 1
    logger.debug("zip_folder 完了: %d ファイル追加, dst=%s", added, dst)
    return dst


def zip_files(files: Sequence[str | Path], dst: str | Path) -> Path:
    """ファイルを選んで zip に圧縮する（zip 内はフラットに並ぶ）。

    Args:
        files: 圧縮するファイルパスのリスト。
        dst: 出力する zip のパス。親フォルダがなければ自動作成される。

    Returns:
        作成した zip のパス。

    Raises:
        FileNotFoundError: files の中に存在しないファイルがある場合。
        ValueError: zip 内で同じ名前になるファイルが複数ある場合。
        FileExistsError: dst がすでにある場合（上書きしない）。

    dry-run では検査だけして zip は作らず、作るはずだったパスをログに出す。
    """
    paths = [Path(file) for file in files]
    for path in paths:
        if not path.is_file():
            logger.debug("zip_files 失敗: ファイルが存在しません: %s", path)
            raise FileNotFoundError(f"ファイルが見つかりません: {path}")

    # zip の中身はフラットなので、同じ名前が2つあると片方が消える。
    # Windows のファイル名は大文字小文字を区別しないため、
    # 名前だけを見るときは大文字小文字を無視して比べる。
    names = [path.name.casefold() for path in paths]
    duplicated = sorted({path.name for path in paths if names.count(path.name.casefold()) > 1})
    if duplicated:
        logger.debug("zip_files 失敗: 同名ファイルが複数: %s", duplicated)
        raise ValueError(
            f"zip の中で同じ名前になるファイルが複数あります: {', '.join(duplicated)}\n"
            "そのまま圧縮すると片方が消えるため、ファイル名を変えるか、"
            "フォルダごと zip_folder で圧縮してください。"
        )

    dst = Path(dst)
    # すでにある zip は上書きしない（上書きすると前の中身が消えて戻せないため）。
    _ensure_zip_absent(dst)
    if is_dry_run():
        dry_run_log("%d ファイルを zip にまとめる: %s", len(paths), dst)
        return dst
    # 出力先の親フォルダはここで用意する。atomic_write は勝手に作らない
    dst.parent.mkdir(parents=True, exist_ok=True)
    logger.debug("zip_files 開始: %d ファイル, dst=%s", len(paths), dst)

    # ここでも一時ファイルへ書き、完成してから出力先へ置き換える。
    with (
        atomic_write(dst) as tmp,
        zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf,
    ):
        for path in paths:
            # zip 内のパスはファイル名だけにする（フォルダは付けない）。
            zf.write(path, path.name)
    logger.debug("zip_files 完了: %d ファイル追加, dst=%s", len(paths), dst)
    return dst


def _ensure_zip_absent(dst: Path) -> None:
    """``dst`` がすでにあれば止める。

    「まとめてから元のファイルを消す」使い方で同じ名前の zip を上書きすると、
    前にまとめた中身が消えて戻せない。上書きしたいときは、呼び出し側が先に消す。
    """
    if dst.exists():
        logger.debug("zip 作成を中止: 出力先がすでにあります: %s", dst)
        raise FileExistsError(
            f"zip がすでにあります: {dst}\n"
            "上書きすると前にまとめた中身が消えて戻せないため、止めました。\n"
            "対処: 別の名前にしてください。"
            "上書きしてよいときは、先に delete_file() で消してください。"
        )


@measure
def unzip(src: str | Path, dst: str | Path | None = None) -> Path:
    """zip を展開する。

    Windows のエクスプローラーで作られた zip（ファイル名が cp932）も
    文字化けせずに展開できる（UTF-8 の zip はそのまま正しく読まれる）。

    Args:
        src: 展開する zip のパス。
        dst: 展開先フォルダ。省略すると zip の隣に同名フォルダ（data.zip → data\\）。
             同名ファイルがあれば上書きされる。

    Returns:
        展開先フォルダのパス。

    Raises:
        FileNotFoundError: src が存在しない場合（dry-run でも確かめる）。

    dry-run では展開せず（展開先フォルダも作らず）、ログだけ出す。
    """
    src = Path(src)
    if not src.is_file():
        logger.debug("unzip 失敗: zip が存在しません: %s", src)
        raise FileNotFoundError(f"zip が見つかりません: {src}")
    # 展開先を省略したときは、zip の隣に同名フォルダを作る（data.zip → data\）。
    dst = Path(dst) if dst else src.with_suffix("")
    if is_dry_run():
        # 展開先フォルダも作らず、ログだけ出して止まる。
        dry_run_log("zip を展開: %s → %s", src, dst)
        return dst
    # 展開先が無いときは作る。既にあれば、中身を残したまま上書きで展開する。
    dst.mkdir(parents=True, exist_ok=True)
    logger.debug("unzip 開始: src=%s, dst=%s", src, dst)

    # UTF-8 フラグのないエントリ（Windows 製 zip）にだけ cp932 を適用する。
    with zipfile.ZipFile(src, metadata_encoding=CP932) as zf:
        zf.extractall(dst)
        entry_count = len(zf.namelist())
    logger.debug("unzip 完了: %d エントリ展開, dst=%s", entry_count, dst)
    return dst
