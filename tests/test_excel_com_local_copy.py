"""Excel の作業コピー（ローカルコピー）の片付けのテスト。

Excel が無い PC でも動かすため、``DispatchEx`` を差し替えて偽の Excel を返す。
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from openpyxl import Workbook

from comken.core.files import ops
from comken.toolbox.excel import Excel
from comken.toolbox.windows.excel_com import ExcelCOMHandler
from tests.file_times import set_created_seconds_ago

# 実機の EXCEL.EXE が Quit() のあとファイルを手放すまでの時間の代わり
RELEASE_AFTER_SECONDS = 1.0


@pytest.fixture(autouse=True)
def temp_folder(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """作業コピーの置き場をテストごとの一時フォルダにする（本物の一時フォルダを片付けさせない）。"""
    folder = tmp_path_factory.mktemp("temp")
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _make_stale(path: Path) -> None:
    set_created_seconds_ago(path, ops.STALE_LOCAL_COPY_SECONDS + 60)


def test_close_waits_until_excel_releases_local_copy(tmp_path) -> None:
    path = tmp_path / "data.xlsx"
    path.write_bytes(b"workbook")
    excel_app = MagicMock()
    with patch("win32com.client.DispatchEx", return_value=excel_app):
        # -1 は「大きさに関係なくコピーする」
        handler = ExcelCOMHandler(path, local_copy_threshold_mb=-1)
    working_path = Path(excel_app.Workbooks.Open.call_args.kwargs["Filename"])
    assert working_path != path.resolve()

    def quit_but_keep_file() -> None:
        # 開いたままのファイルは、Windows では「別のプロセスが使用中」で消せない
        handle = working_path.open("rb")
        threading.Timer(RELEASE_AFTER_SECONDS, handle.close).start()

    excel_app.Quit.side_effect = quit_but_keep_file

    handler.close()

    assert not working_path.exists()


def test_working_copy_name_lets_leftovers_be_found(tmp_path, temp_folder) -> None:
    path = tmp_path / "data.xlsx"
    path.write_bytes(b"workbook")
    excel_app = MagicMock()
    with patch("win32com.client.DispatchEx", return_value=excel_app):
        handler = ExcelCOMHandler(path, local_copy_threshold_mb=-1)
    working_path = Path(excel_app.Workbooks.Open.call_args.kwargs["Filename"])

    assert working_path.parent == temp_folder.resolve()
    assert working_path.name.startswith(ops.EXCEL_WORKING_COPY_PREFIX)
    handler.close()


def test_making_working_copy_removes_stale_leftovers(tmp_path, temp_folder) -> None:
    stale_copy = temp_folder / f"{ops.EXCEL_WORKING_COPY_PREFIX}old.xlsx"
    stale_copy.write_bytes(b"old")
    _make_stale(stale_copy)
    # 同時に動いている別の実行の作業コピーは、作ったばかりなので残す。
    # copy2 で元ファイルの更新日時を引き継ぐので、更新日時は古いことがある
    running_copy = temp_folder / f"{ops.EXCEL_WORKING_COPY_PREFIX}running.xlsx"
    running_copy.write_bytes(b"running")
    old_time = time.time() - ops.STALE_LOCAL_COPY_SECONDS - 60
    os.utime(running_copy, (old_time, old_time))
    # comken が作ったものではないファイルは古くても触らない
    other_file = temp_folder / "tmpother.xlsx"
    other_file.write_bytes(b"other")
    _make_stale(other_file)
    path = tmp_path / "data.xlsx"
    path.write_bytes(b"workbook")

    with patch("win32com.client.DispatchEx", return_value=MagicMock()):
        ExcelCOMHandler(path, local_copy_threshold_mb=-1).close()

    assert not stale_copy.exists()
    assert running_copy.exists()
    assert other_file.exists()


def test_unc_working_copy_uses_same_name(tmp_path, monkeypatch) -> None:
    path = tmp_path / "data.xlsx"
    Workbook().save(path)
    # UNC のブックだけ作業コピーを使う。ここでは UNC とみなさせる
    monkeypatch.setattr(Excel, "_is_unc_path", staticmethod(lambda _path: True))

    excel = Excel(path)
    with excel:
        working_path = excel._working_path

    assert working_path.name.startswith(ops.EXCEL_WORKING_COPY_PREFIX)
    assert not working_path.exists()
