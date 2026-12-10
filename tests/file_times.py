"""テスト用に、ファイル・フォルダの作った日時を書き換える。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pywintypes
import win32con
import win32file


def set_created_seconds_ago(path: Path, seconds: float) -> None:
    """``path`` の作った日時・更新日時を ``seconds`` 秒前にする。

    ``os.utime`` では作った日時を変えられないので、Win32 API で書き換える。
    """
    past = pywintypes.Time(int((datetime.now(UTC) - timedelta(seconds=seconds)).timestamp()))
    handle = win32file.CreateFile(
        str(path),
        win32con.GENERIC_WRITE,
        0,
        None,
        win32con.OPEN_EXISTING,
        # フォルダを開くにはこの指定が要る
        win32con.FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    try:
        win32file.SetFileTime(int(handle), past, past, past)
    finally:
        handle.Close()
