# Excel API

Excel と CSV は、どちらも `Table` を読み書きする入口です。Excel固有のシート操作だけが `Excel` にあります。
**読み取り専用も含めて `with` の中でだけ操作する**——`with` を外れた `Sheet` / `Excel` /
`ExcelTable` を触ると `TableError` で止まる（→ [`with` 必須](#with-必須)）。

```python
from comken.core.table import Table
from comken.toolbox.excel import Excel

with Excel("顧客.xlsx") as excel:
    excel.write("PY_顧客", "PY_T_顧客", Table(["顧客ID", "氏名"], [{"顧客ID": "001", "氏名": "山田"}]))

with Excel("顧客.xlsx", read_only=True) as excel:
    rows = excel.data_sheet("PY_顧客").table("PY_T_顧客").read()
```

## シート名を候補から選ぶ

業務ファイルでよくある「バージョン違いでシート名が違う」候補違いを
`Excel.find_sheet(*candidates)` で吸収する。

```python
with Excel("一覧.xlsx", read_only=True) as excel:
    # config の SHEET_NAME = [Sheet1, 一覧] を渡して、使える方を選ぶ
    candidates = config.SOURCE.SHEET_NAME
    sheet_name = excel.find_sheet(*candidates)  # 見つかった str だけ返す
    table = excel.read(sheet_name)  # Table が返る
    for row in table.to_rows():
        ...
```

データシート（`PY_` 接頭辞付き）を候補に入れても所属判定はそのままなので、
業務ロジック上は **表示用シート名だけを候補にする** こと。

## データシートとテーブル

**名前は接頭辞込みで書く。** Python が書き換えるデータシートは `PY_`、Excel の
テーブルは `PY_T_` で始める。comken は接頭辞を補わないので、
`create_data_sheet("顧客")` のように書くと `ExcelError` で止まる（メッセージに
そのまま書き写せる正しい書き方が出る）。

`create_data_sheet("PY_顧客")` は `PY_顧客` シートを作ります。テーブル名を省略できるのは、そのシートにテーブルが1つだけある場合です。複数ある場合は `table("名前")` と明示します。

シート全体を Excel の構造化テーブル（`create_table()` で作る、リボンに出てくる正式なテーブルオブジェクト）として自動的に扱う機能はありません。1シートに複数の構造化テーブルがある場合は `table("名前")` で明示します。`Excel.read()` でシートの使用範囲全体を Python の `Table` として読む方法は「数式」節を参照してください（**Excel の構造化テーブルと comken の `Table` クラスは別物**です。`Excel.read()` は構造化テーブルの有無に関係なく、シートの使用範囲を comken の `Table` に変換します）。

`create_table("PY_T_名前", table)` に渡す名前は Excel がテーブル名に使えない形式
（先頭が数字・セル参照と紛らわしい形・空白・特殊文字を含む）で `ExcelError` が
出ます。エラーメッセージはそのまま非エンジニアへ届くため、**事前に `help` シートなどで
命名ルールを書いておく**のが安全です。

### 読むだけの表は接頭辞が無くても読める

`Sheet.table()` は**どのシートでも**呼べる。接頭辞は補わず、渡された名前をそのまま
探すので、ODBC のクエリや人が作った表も `table("クエリ1")` で読み取れる。

```python
with Excel("顧客.xlsx", read_only=True) as excel:
    rows = excel.sheet("Sheet1").table("クエリ1").read()
```

**書き込みは自分の接頭辞の表だけ。** `ExcelTable.replace()` / `append()` は
書き込み前に「シートが `PY_` で始まり、テーブルが `PY_T_` で始まる」を確かめ、
違えば `ExcelError` で止まる（他の仕組みが作った表へ Python が書き込まないため）。

## 表を書く（`write`）

`Excel.write("PY_顧客", "PY_T_顧客", table)` は、データシート（`PY_顧客`）と
テーブル（`PY_T_顧客`）を**無ければ作り、あれば中身を全部置き換える**。
同じコードを何回実行しても止まらない（1回目は新規作成、2回目以降は中身の置き換え）。

```python
with Excel("顧客.xlsx") as excel:
    excel.write("PY_顧客", "PY_T_顧客", table)
```

- シート名（`PY_` 始まり）とテーブル名（`PY_T_` 始まり）を別々に書く。
  どちらも接頭辞が無ければ `ExcelError`
- データシートが無ければ作る。既にあればそのまま使う（シート内の他のテーブルや
  書式はそのまま残る）
- テーブルの置き換えは `ExcelTable.replace` と同じ安全装置が効く。既存の見出しに
  無い列は `ExcelError`、人が入れた数式は既定でエラーになる
- 使い分け: **普段は `write`** を使う。**新規であることを保証したいとき**
  （同名のシートやテーブルが既にあり、気づいて止まりたいとき）は
  `create_data_sheet` と `create_table` を使う

## 表示用シート

帳票のように書式や自由セル配置が必要なシートは `create_sheet("集計")` で作る。シート名はそのまま使われ、`PY_` 接頭辞は付きません。戻り値の `Sheet` ではセル・書式・ウィンドウ固定・列幅・行高などの表示用 API が使えます。`table()` は読み取り用に使えます（`replace` / `append` は接頭辞の検査で止まる）。`create_sheet()` は複数回呼んで何枚でも追加でき、既存テストや管理表の動作は変わりません。

## 数式

- **`read_value` / `read_range` は数式セルで計算結果を返す。** `force_com=True` で
  キャッシュを無視して Excel 実機で強制再計算できる。`Sheet.read_range` は `Table` を返す。
- **`Excel.read(sheet_name, *, header_row=1, force_com=False) -> Table`** が
  シート全体の見出し付き読み取りの公開 API（`read_computed_rows_as_dicts` の後継）。
  未計算の数式だけ内部でCOMに昇格する。`force_com=True` で強制再計算。
- **`replace()` / `append()` が数式を潰すときは `ExcelError` で止まる。**
  数式を値へ上書きしてよいときだけ `allow_formula_overwrite=True` を明示する
- 数式そのものを読みたいときは `Sheet.read_formula(cell)` を使う
  （`read_value` は計算結果を返すため、数式判定には使えない）

## 列を1本だけ読む（`read_column`）

`Sheet.read_column(col, *, header_row=1, force_com=False) -> Table` は、1列だけを
見出し付きで読む。同名見出しが複数本あるシートで1列ずつ読みたいときに使う。

```python
ids = sheet.read_column("G").column("お客様ID")
```

見出しがシートの1行目にない（タイトル行や結合セルの下にある）ときは `header_row` で
指定する。`header_row=2` なら `G2:G{最終行}` を読み、G2 を見出し・G3 以降をデータとして扱う。

## ストリーム読み取り（大量データ）

`Sheet.iter_rows(*, header_row=1) -> Iterator[dict[str, Any]]` は、見出し行の次から
1 行ずつ `{列名: 値}` の dict で流す。**数万件以上のシート**では `read()` /
`read_range()` ではなくこちらを使う。シート全体をメモリに展開しない。

- 戻り値は `read_range` の数式なし経路と同じ形（空セルは `""`、それ以外はセルの値そのまま）。
  見出しは `str(value)`。
- 数式セルは保存済みの計算値（openpyxl の `data_only=True`）。**計算値が保存されていない
  数式セルに当たったら `ExcelError`**（「Excel で開いて保存し直すか、
  `read_range(force_com=True)` を使ってください」）。COM で全件再計算する経路は持たない。
- `Excel(path, read_only=True)` で開いた Excel でしか使えない。
  `read_only=False` で呼んだら `ExcelError`（呼んだ時点で発火する）。
- 見出し行の空セル・重複は `read_range` と同じ例外クラス／文言で、呼んだ時点で止める。
- 全部空の行は飛ばす（`read_only` のストリームは末尾に空行を報告することがあるため）。
- 途中で `break` しても、`finally` でストリーム Workbook を閉じるため
  Windows でもファイルをリネームできる。

```python
with Excel("big.xlsx", read_only=True) as excel:
    sheet = excel.sheet("Sheet1")
    for row in sheet.iter_rows():
        process(row)
```

## 保存とCOM

正常に `with` を抜けたときだけ自動保存します。例外終了、`read_only=True`、dry-run では保存しません。保存時は同じフォルダの一時ファイルへ書き、再度開けることとVBAが変化していないことを確認してから元ファイルを置き換えます。

`ExcelTable.read()` はExcelテーブルの `ref` 内だけを読み、常に `Table` を返します。保存済みの数式キャッシュがない場合だけ内部でCOMへ切り替えます。キャッシュの有無にかかわらず再計算した値が必要なら `read(force_com=True)` を使います。シート全体を `Table` としてCOMで読む公開APIはありません。

`Excel(path)` はUNCパス（`\\server\share\...`）なら書き込み時だけ自動的にローカルコピーを使います（`local_copy=True` で強制、`local_copy=False` で無効化）。

**openpyxl で保存すると消えるものがあるブックは、保存せずに止めます。** openpyxl が読み書きしない
次のものが元のブックにあると、保存の直前に `ExcelError` を出し、元ファイルは変えません（dry-run でも止めます）。

- Power Query・外部データの接続
- 図形・テキストボックス（グラフと画像は残るので止めない）
- スライサー・タイムライン
- フォームコントロール（ボタン・チェックボックスなど）・ActiveX コントロール
- 画像（Pillow が入っていないときだけ）

変更していなければ（読むだけなら）止まりません。こうしたブックの更新と保存は `ExcelCOMHandler` で行います
（Power Query の更新は `refresh_all()`。[Windows 操作](windows.md#excelcomhandler)）。Python で作った表を
取り込みたいときは、別のブックに書き出して、そちらを Power Query などで読み込みます。

既存ブックは表示用シートとデータシートを分け、Pythonから扱う表には `PY_` シートと `PY_T_` テーブルの接頭辞を付けます（接頭辞は自分で書きます）。既存のセル範囲を自動でテーブル化することはありません。

## エンジン切り替え（`engine` 引数）

openpyxl で開くと遅い重いブック（ピボット多数など）を Excel COM（pywin32）経由で
開くための切り替えが `Excel(..., engine="com")`。既定の `engine="openpyxl"` は
既存と同じ動作。

```python
with Excel("重い.xlsx", engine="com", local_copy=False) as excel:
    for row in excel.read("Sheet1").to_rows():
        ...
```

- `engine="com"` のとき `Excel` は内部で `ExcelCOMHandler` を保持する。`__enter__` /
  `__exit__` で自動的に開き、COM プロセスは `with` 終了時に必ず閉じる。
- `local_copy` の対応:
  - `True` → `ExcelCOMHandler(local_copy_threshold_mb=-1)` でサイズに関係なく常にローカルコピー
  - `False` → `ExcelCOMHandler(local_copy_threshold_mb=inf)` でコピーしない
  - `None`（未指定）→ `ExcelCOMHandler` 既定（10 MB 超でコピー）だが、**`__enter__` で
    一度だけ `UserWarning` を出す**。UNC パスでの事故を減らすため、`local_copy=True`
    か `False` を明示することが望ましい。
- `engine="com"` で動く公開 API は薄い範囲のみ: `read()`、`list_sheets()`、
  `count_sheets()`、`last_row(sheet_name)`、`has_sheet(name)`、および
  `excel.com_handler` プロパティ（`run_macro` / `refresh_all` / `save_as` などの COM 固有 API への
  エスケープハッチ）。
- `engine="com"` で `sheet()` / `data_sheet()` / `create_sheet()` / `create_data_sheet()` /
  `find_sheet()` / `list_data_sheets()` / `save()` / `run_macro()` を呼ぶと
  `TableError` で止める（`Sheet` 系は openpyxl 前提のため）。
- pywin32 が無い PC では `engine="com"` 自体を import 段階で使えない。openpyxl 経路は
  pywin32 非依存なので、普段は `engine="openpyxl"` のままで良い。

## 既存セル範囲をテーブル化（`convert_range_to_table`）

表示用シート上に既に書き込まれている表を、そのセル値を保ったまま Excel テーブルに
変換する。`Sheet.create_table()` が「新規 `Table` を書き込んで作る」のに対し、
こちらは「既存の値をそのまま `ref` として登録する」操作。

```python
with Excel("帳票.xlsx") as excel:
    excel.convert_range_to_table(
        "集計",
        range="A1:E100",
        table_name="集計",
    )
```

- 安全性判定: 次のいずれかに該当すれば対応する例外で止める。
  - 見出し行のセルが空 → `ExcelError`
  - 範囲内に結合セルがある（A2 が発火した「見出し行より前の行」はタイトルとして許容）
    → `InvalidTableInputError`
  - 範囲がシートの使用範囲外 → `InvalidTableInputError`
  - データ行の途中に全セル空の行がある → `InvalidTableInputError`（行番号入り）
  - 見出し行に重複がある → `ExcelError`
  - `table_name` が Excel の命名規則違反 → `ExcelError`
  - 同名のテーブルが既に存在 → `ExcelError`
- 表示用シート・データシートどちらでも利用可能。接頭辞は補わない
  （指定された名前をそのまま使う）。
- `engine="com"` で呼ぶと `TableError`（openpyxl 経路のみ対応）。

## `with` 必須

`CSV` / `Excel` は**読み取り専用でも `with` 必須**。`with` を外れたインスタンスを触ると
`TableError` で停止する。`Excel` については、`with` を使わないとローカル作業
コピーが消されず残ってしまう実バグがあるため。

## 関連

- [README](../../README.md) — ライブラリ全体の概要
- 公開 API — 型ヒント付き署名・引数・戻り値・例外（`python tools\export_for_chat.py` で生成。git では管理しない）

