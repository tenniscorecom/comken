"""テスト全体の共通設定。"""

import tempfile
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def temp_folder(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """一時フォルダの置き場を、テストごとに pytest の作業フォルダの中へ向ける。

    ライブラリは一時ファイル・フォルダを OS の一時フォルダに作る。テストは ``with`` を
    抜けずに終わるものも多く、本物の一時フォルダに残骸が毎回たまっていた。
    pytest の作業フォルダは古い実行の分が自動で消える。
    ``tmp_path`` の外に作るのは、``tmp_path`` に余計なものが無いことを確かめるテストがあるため。
    """
    folder = tmp_path_factory.mktemp("temp")
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    # 子プロセス（テストから起動する python など）も同じ場所を使うように
    monkeypatch.setenv("TEMP", str(folder))
    monkeypatch.setenv("TMP", str(folder))
    return folder
