# Windows

[README（ドキュメントの入口）へ戻る](../../README.md)

| やりたいこと | 使うもの |
|---|---|
| マクロ・パスワード付き保存・Power Query の更新 | [`ExcelCOMHandler`](#excelcomhandler) |
| ダウンロード・デスクトップの場所を知る | `Paths` |
| 残った Excel を確かめる・終わらせる | `is_excel_running` / `kill_excel` |
| ウィンドウを前面に出す | `WindowHandler` |
| レジストリを読む | `RegistryHandler` |

## ExcelCOMHandler

ふつうの読み書きは [`Excel`](excel.md) を使う。Excel 本体でしかできないことだけ、こちらを使う。

```python
from comken.toolbox.windows.excel_com import ExcelCOMHandler

with ExcelCOMHandler("data.xlsx") as h:
    table = h.read("Sheet1")
    h.run_macro("Module1.UpdateData")
    h.refresh_all()                        # Power Query などを「すべて更新」し、終わるまで待つ
    h.save()                               # 呼ばないと保存されない
    h.save_as("output.xlsx", read_pw=READ_PW, write_pw=WRITE_PW)   # 片方だけでもよい
```

- **自動では保存しない。** 変更を残すなら `save()` か `save_as()` を呼ぶ
- `save_as()` の形式は元のファイルと同じ。変えるときは `file_format=FileFormat.CSV`（`comken.toolbox.windows`）
- **`refresh_all()` は、更新が成功したかを判定しない。** 必要なら、更新後の件数や日付を確かめる
- Power Query のあるブックは、保存もこちらで行う（`Excel` では保存で止まる）

## そのほか

```python
import win32con

from comken.toolbox.windows import Paths, is_excel_running, kill_excel
from comken.toolbox.windows.registry import RegistryHandler
from comken.toolbox.windows.window import WindowHandler

Paths.downloads()                      # OneDrive などに移してあっても、実際の場所が返る
Paths.desktop()

WindowHandler("メモ帳").activate()

with RegistryHandler(win32con.HKEY_CURRENT_USER, r"Software\MyApp") as r:
    value = r.read("SettingName")

if is_excel_running():                 # 人が使う PC では、警告だけにする
    logger.warning("Excel が起動中です。前回の処理の残骸の可能性があります")
kill_excel()                           # 無人の PC だけで使う
```

**`kill_excel()` は、人が開いている Excel も終わらせる。** 保存していない変更は失われる。
