# Windows 操作

[README（ドキュメントの入口）へ戻る](../../README.md)

README の「Windows」から移した、モジュールを使うときの詳しい説明です。

## Windows

| やりたいこと | 使うもの |
|---|---|
| Excel 本体で数式を計算する・マクロを動かす・パスワード付きで保存する・Power Query を更新する | `ExcelCOMHandler` |
| ウィンドウを前面に出す | `WindowHandler` |
| レジストリを読む | `RegistryHandler` |
| ダウンロード・デスクトップなどのフォルダの場所を知る | `Paths` |
| 残った Excel のプロセスを確かめる・終了させる | `is_excel_running` / `kill_excel` |

通常の Excel 読み書きは `Excel` と `Table` を使う。数式キャッシュが不足すると
`ExcelTable.read()` が自動で COM に昇格する。`ExcelCOMHandler` の直接利用は、特殊な
COM 操作やパスワード保存が必要な場合に限定する。

### ExcelCOMHandler

```python
from comken.toolbox.windows.excel_com import ExcelCOMHandler

SHEET = "Sheet1"
DATA_ROW = 2
DATA_COL = 3
MACRO_NAME = "Module1.UpdateData"
READ_PW = "読み取りPW"
WRITE_PW = "書き込みPW"

with ExcelCOMHandler("data.xlsx") as h:
    value = h.read_cell(SHEET, row=DATA_ROW, col=DATA_COL)
    rows = h.read_row_values(SHEET)
    table = h.read(SHEET)
    last_row = h.last_row(SHEET)

    h.run_macro(MACRO_NAME)

    # Power Query などの外部データ接続を「すべて更新」し、終わるまで待つ
    h.refresh_all()

    # 上書き保存。close() は保存せずに閉じるため、変更を残すなら必ず呼ぶ
    h.save()

    # 別名保存。保存形式（FileFormat）は元ファイルと同じ形式が自動で使われる
    h.save_as("output.xlsx", read_pw=READ_PW, write_pw=WRITE_PW)
    # パスワードはそれぞれ省略可。読み取りPWだけ・書き込みPWだけの保護もできる
    # h.save_as("output.xlsx", read_pw=READ_PW)  # 読み取り保護のみ

    # 形式を変換して保存する場合だけ file_format を明示する
    # from comken.toolbox.windows import FileFormat
    # h.save_as("output.csv", file_format=FileFormat.CSV)
```

列マッピングによる CSV / Excel 間の転記には ``Table.transfer_from()``（[`comken.core.table.Table.transfer_from`](../機能/core.md#tabletransfer_from転記)）を使う。
Excel COM は、パスワード保存やマクロなど COM が必要な操作に限定する。

`refresh_all()` は、バックグラウンド更新の接続も含めて更新が終わるまで待つ。
更新が成功したかどうかは判定しない（必要なら、更新後の表の件数や日付を呼び出し側で確かめる）。
Power Query を持つブックは、更新後の保存も `ExcelCOMHandler` で行うこと。`Excel`（openpyxl）は
クエリの定義を残せないため、保存しようとすると `ExcelError` で止まる。

### WindowHandler

```python
from comken.toolbox.windows.window import WindowHandler

WINDOW_TITLE = "メモ帳"

w = WindowHandler(WINDOW_TITLE)
w.activate() # ウィンドウを前面に表示
```

### RegistryHandler

```python
import win32con
from comken.toolbox.windows.registry import RegistryHandler

SETTING_KEY = "SettingName"

with RegistryHandler(win32con.HKEY_CURRENT_USER, r"Software\MyApp") as r:
    value = r.read(SETTING_KEY)
```

### よく使うフォルダ（Paths）

`Path(__file__).parent / ".." / "Downloads"` のような組み立てをしなくてよい。

```python
from comken.toolbox.windows import Paths

Paths.downloads()   # → C:\Users\xxx\Downloads
Paths.desktop()     # → C:\Users\xxx\OneDrive\Desktop（リダイレクトされている場合）
```

### Excel 孤立プロセスの後始末（is_excel_running / kill_excel）

```python
from comken.toolbox.windows import is_excel_running, kill_excel

# 無人実行の PC: 自動処理の開始前に前回の残骸を片付ける
kill_excel()   # ※ ユーザーが開いている Excel も終了する（未保存の変更は失われる）

# 人が使う PC: 警告だけ出す（作業中の Excel を殺さない）
if is_excel_running():
    logger.warning("Excel が起動中です。前回の処理の残骸の可能性があります")
```

---

## 関連

- [README](../../README.md) — ライブラリ全体の概要と環境構築
- 公開 API — 型ヒント付き署名・引数・戻り値・例外（`python tools\export_for_chat.py` で生成。git では管理しない）
