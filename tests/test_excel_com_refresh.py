"""``ExcelCOMHandler.refresh_all()``（Power Query などの「すべて更新」）のテスト。

Excel が無い PC でも動かすため、``DispatchEx`` を差し替えて偽の Excel を返す。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from comken.exceptions import ExcelError
from comken.toolbox.windows.excel_com import ExcelCOMHandler

_OLEDB = 1
_TEXT = 4


def _connection(connection_type: int, background: bool) -> SimpleNamespace:
    """``Workbook.Connections`` の要素の代わり。"""
    return SimpleNamespace(
        Type=connection_type,
        OLEDBConnection=SimpleNamespace(BackgroundQuery=background),
    )


def _open_handler(
    tmp_path, connections: list[SimpleNamespace]
) -> tuple[ExcelCOMHandler, MagicMock]:
    """偽の Excel で ``ExcelCOMHandler`` を開く。"""
    path = tmp_path / "query.xlsx"
    path.write_bytes(b"")
    excel_app = MagicMock()
    excel_app.Workbooks.Open.return_value.Connections = connections
    with patch("win32com.client.DispatchEx", return_value=excel_app):
        handler = ExcelCOMHandler(path)
    return handler, excel_app


def test_refresh_all_runs_in_foreground_and_restores_setting(tmp_path) -> None:
    query = _connection(_OLEDB, background=True)
    handler, excel_app = _open_handler(tmp_path, [query])
    background_during_refresh = []
    excel_app.Workbooks.Open.return_value.RefreshAll.side_effect = lambda: (
        background_during_refresh.append(query.OLEDBConnection.BackgroundQuery)
    )

    handler.refresh_all()

    assert background_during_refresh == [False]
    assert query.OLEDBConnection.BackgroundQuery is True
    excel_app.CalculateUntilAsyncQueriesDone.assert_called_once_with()


def test_refresh_all_keeps_foreground_connection_as_is(tmp_path) -> None:
    query = _connection(_OLEDB, background=False)
    text = _connection(_TEXT, background=False)
    handler, _ = _open_handler(tmp_path, [query, text])

    handler.refresh_all()

    assert query.OLEDBConnection.BackgroundQuery is False
    assert text.OLEDBConnection.BackgroundQuery is False


def test_refresh_all_failure_raises_excel_error_and_restores_setting(tmp_path) -> None:
    query = _connection(_OLEDB, background=True)
    handler, excel_app = _open_handler(tmp_path, [query])
    excel_app.Workbooks.Open.return_value.RefreshAll.side_effect = RuntimeError("source missing")

    with pytest.raises(ExcelError, match="すべて更新"):
        handler.refresh_all()

    assert query.OLEDBConnection.BackgroundQuery is True
