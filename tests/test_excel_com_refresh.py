"""``ExcelCOMHandler.refresh_all()``（Power Query などの「すべて更新」）のテスト。

Excel が無い PC でも動かすため、``DispatchEx`` を差し替えて偽の Excel を返す。
"""

from __future__ import annotations

from unittest.mock import MagicMock, call, patch

from comken.toolbox.windows.excel_com import ExcelCOMHandler


def test_refresh_all_waits_for_background_queries_after_refresh(tmp_path) -> None:
    path = tmp_path / "query.xlsx"
    path.write_bytes(b"")
    excel_app = MagicMock()
    with patch("win32com.client.DispatchEx", return_value=excel_app):
        handler = ExcelCOMHandler(path)
    excel_app.reset_mock()

    handler.refresh_all()

    # 更新を始めてから待つ順番でないと、待つ対象が無いまま戻ってしまう
    assert excel_app.mock_calls == [
        call.Workbooks.Open().RefreshAll(),
        call.CalculateUntilAsyncQueriesDone(),
    ]
