"""``ExcelCOMHandler`` がローカルコピーを閉じるときに消せることのテスト。

Excel が無い PC でも動かすため、``DispatchEx`` を差し替えて偽の Excel を返す。
"""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from comken.toolbox.windows.excel_com import ExcelCOMHandler

# 実機の EXCEL.EXE が Quit() のあとファイルを手放すまでの時間の代わり
RELEASE_AFTER_SECONDS = 1.0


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
