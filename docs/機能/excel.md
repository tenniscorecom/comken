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
    rows = excel.read_table("PY_T_顧客")  # テーブル名だけで読める
```

## 表を名前で読み書きする

**表はテーブル名だけで指定する。** Excel のテーブル名はブック全体で重複しないので、シート名は要らない
（シート名が要るのは、`write` で表を新しく作るときだけ）。Access の `db.read_table("T_…")` と同じ並び。

| やりたいこと | 書き方 | engine="com" |
|---|---|---|
| 読む | `excel.read_table("顧客")` | 使える（同じ値） |
| 中身を全部置き換える | `excel.replace_table("PY_T_顧客", table)` | 使えない（`TableError`） |
| 末尾に足す | `excel.append_table("PY_T_顧客", rows)` | 使えない |
| 無ければ作り、あれば置き換える | `excel.write("PY_顧客", "PY_T_顧客", table)` | 使えない |

書き込みは、シート `PY_`・テーブル `PY_T_` の表だけ（それ以外は `ExcelError`）。
数式を値で上書きしてよいときは `allow_formula_overwrite=True` を渡す（`replace_table` / `append_table`）。

読むときは `engine="openpyxl"`（既定）でも `engine="com"` でも同じ書き方・同じ値で読める。

```python
with Excel("顧客.xlsx", read_only=True) as excel:
    customers = excel.read_table("顧客")

with Excel("重い.xlsx", engine="com", local_copy=False) as excel:
    customers = excel.read_table("顧客")  # 同じ書き方
```

| | `read_table("名前")` | `read("シート名")` |
|---|---|---|
| 読む範囲 | テーブルの範囲だけ（表の外のタイトル行などは混ざらない） | シートの使用範囲全体 |
| 値 | セルの値のまま（空は `""`、`types=` の列だけ変換。`Sheet.table().read()` と同じ） | セルの値のまま |
| engine | openpyxl / COM の両方で同じ | openpyxl / COM の両方で同じ |

- COM は整数も `1001.0` で返し、日時にタイムゾーンが付くが、`Excel` は openpyxl で読んだときと同じ
  `1001` / タイムゾーンなしの日時にそろえて返す（`read` / `read_table` / 数式のための COM 切り替えのどれでも）

## どのクラスを使うか

```mermaid
flowchart TD
    start["Excel で何をする？"] --> pw{"パスワード付きで保存する<br/>Power Query を更新する"}
    pw -- はい --> com["ExcelCOMHandler<br/>（Excel 本体を使う・Excel 必須）"]
    pw -- いいえ --> rich{"Power Query・図形・スライサー・ボタンが<br/>あるブックを書き換える"}
    rich -- はい --> com
    rich -- いいえ --> heavy{"openpyxl では遅い重いブックを<br/>読むだけ"}
    heavy -- はい --> engine["Excel(path, engine='com')"]
    heavy -- いいえ --> excel["Excel(path)<br/>（openpyxl・Excel 不要・速い）"]
```

VBA マクロは `Excel.run_macro()`（一時的に COM を使う）でも `ExcelCOMHandler.run_macro()` でも動かせる。
ただしボタンなどがあるブックは `Excel` では保存できないので `ExcelCOMHandler` を使う（[保存とCOM](#保存とcom)）。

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

## シートとテーブル

シートは `PY_` で始まるかどうかに関係なく、どれも `sheet("名前")` で取り、`create_sheet("名前")` で作る。
同じ `Sheet` でセル・書式も、テーブルの読み書きもできる。接頭辞で変わるのは **テーブルへの書き込みだけ**。

| | 名前 | 読む | セル・書式を書く | テーブルを書く（`write` / `create_table` / `replace` / `append`） |
|---|---|---|---|---|
| Python が書き換える表 | シート `PY_`・テーブル `PY_T_` で始まる | できる | できる | できる |
| それ以外（帳票、ODBC・人が作った表 `クエリ1` など） | 自由 | できる | できる | 止まる（`ExcelError`） |

**名前は接頭辞込みで書く。** comken は接頭辞を補わないので、`write("顧客", "顧客", table)` や
`create_table("顧客", table)` のように書くと `ExcelError` で止まる（メッセージに
そのまま書き写せる正しい書き方が出る）。

`create_sheet("PY_顧客")` は `PY_顧客` シートを作ります。テーブル名を省略できるのは、そのシートにテーブルが1つだけある場合です。複数ある場合は `table("名前")` と明示します。
`sheet()` で名前を省略できるのは、ブックにシートが1枚だけのときです。

シート全体を Excel の構造化テーブル（`create_table()` で作る、リボンに出てくる正式なテーブルオブジェクト）として自動的に扱う機能はありません。1シートに複数の構造化テーブルがある場合は `table("名前")` で明示します。`Excel.read()` でシートの使用範囲全体を Python の `Table` として読む方法は「数式」節を参照してください（**Excel の構造化テーブルと comken の `Table` クラスは別物**です。`Excel.read()` は構造化テーブルの有無に関係なく、シートの使用範囲を comken の `Table` に変換します）。

`create_table("PY_T_名前", table)` に渡す名前は Excel がテーブル名に使えない形式
（先頭が数字・セル参照と紛らわしい形・空白・特殊文字を含む）で `ExcelError` が
出ます。エラーメッセージはそのまま非エンジニアへ届くため、**事前に `help` シートなどで
命名ルールを書いておく**のが安全です。

### 読むだけの表は接頭辞が無くても読める

接頭辞は補わず、渡された名前をそのまま探すので、ODBC のクエリや人が作った表も
`read_table("クエリ1")` で読み取れる。

```python
with Excel("顧客.xlsx", read_only=True) as excel:
    rows = excel.read_table("クエリ1")
```

**書き込みは自分の接頭辞の表だけ。** `replace_table()` / `append_table()`（`ExcelTable.replace()` / `append()` も）は
書き込み前に「シートが `PY_` で始まり、テーブルが `PY_T_` で始まる」を確かめ、
違えば `ExcelError` で止まる（他の仕組みが作った表へ Python が書き込まないため）。

## 表を書く（`write`）

`Excel.write("PY_顧客", "PY_T_顧客", table)` は、シート（`PY_顧客`）と
テーブル（`PY_T_顧客`）を**無ければ作り、あれば中身を全部置き換える**。
同じコードを何回実行しても止まらない（1回目は新規作成、2回目以降は中身の置き換え）。

```python
with Excel("顧客.xlsx") as excel:
    excel.write("PY_顧客", "PY_T_顧客", table)
```

- シート名（`PY_` 始まり）とテーブル名（`PY_T_` 始まり）を別々に書く。
  どちらも接頭辞が無ければ `ExcelError`
- 1 枚のシートに表は 1 つを基本にする。別の表に重なる書き込みは、行が増えて重なるときも含めて
  `ExcelError` で止まる。並べるときは `create_table(名前, table, "H1")` で位置を決める
- シートが無ければ作る。既にあればそのまま使う（シート内の他のテーブルや
  書式はそのまま残る）
- テーブルの置き換えは `ExcelTable.replace` と同じ安全装置が効く。既存の見出しに
  無い列は `ExcelError`、人が入れた数式は既定でエラーになる
- 使い分け: **普段は `write`** を使う。**新規であることを保証したいとき**
  （同名のシートやテーブルが既にあり、気づいて止まりたいとき）は
  `create_sheet` と `create_table` を使う

## 帳票のシート

帳票のように書式や自由セル配置が必要なシートも `create_sheet("集計")` で作る。シート名はそのまま使われ、`PY_` 接頭辞は付きません。戻り値の `Sheet` ではセル・書式・ウィンドウ固定・列幅・行高などの API が使えます。

## 数式

読み方の一覧（数式セルは、どれも計算結果を返す。`read_formula` だけは数式そのもの）:

| 読み方 | 範囲 | 戻り値 | 未計算の数式 | 向いている場面 |
|---|---|---|---|---|
| `Sheet.read_value(cell)` | 1セル | 値 | COM で計算する | 特定のセルを1つ読む |
| `Sheet.read_range(...)` | 指定した範囲 | `Table` | COM で計算する | 範囲を表として読む |
| `Excel.read(sheet_name)` | シートの使用範囲全体 | `Table` | COM で計算する | 見出し付きのシートを丸ごと読む |
| `Excel.read_table(name)` | 構造化テーブルの中だけ | `Table` | COM で計算する | テーブル名だけで読む（engine によらず同じ） |
| `ExcelTable.read()` | 構造化テーブルの中だけ | `Table` | COM で計算する | `sheet(…).table("名前")` の表を読む |
| `Sheet.read_column(col)` | 1列 | `Table` | COM で計算する | 同名の見出しが複数ある列を1本ずつ読む |
| `Excel.iter_rows(sheet_name)` | シート全体を1行ずつ | 行の `dict` を1つずつ | `ExcelError` で止まる | メモリに載らないほど大きなシート |
| `Sheet.read_formula(cell)` | 1セル | 数式の文字列 | — | 数式かどうかを調べる |

`force_com=True` を渡すと、保存済みの計算結果を使わず Excel 本体で計算し直す（`iter_rows` と `read_formula` 以外）。

```mermaid
flowchart LR
    read["read 系"] --> q{"未計算の数式がある<br/>または force_com=True"}
    q -- いいえ --> cache["保存済みの計算結果を<br/>openpyxl で読む（速い）"]
    q -- はい --> com["Excel 本体（COM）で<br/>計算し直して読む"]
    cache --> t["Table"]
    com --> t
```

- **`Excel.read(sheet_name, *, header_row=1, force_com=False) -> Table`** が
  シート全体の見出し付き読み取りの公開 API（`read_computed_rows_as_dicts` の後継）。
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

`Excel.iter_rows(sheet_name, *, header_row=1) -> Iterator[dict[str, Any]]` は、見出し行の次から
1 行ずつ `{列名: 値}` の dict で流す。表をメモリに作らず、ブック全体も読み込まない。

**速さのためではなく、メモリのための読み方**。2 万行 × 20 列で測ると、`read()` は約 6 秒・34MB、
`iter_rows()` は約 12 秒・4MB（数式の計算値を確かめるため、ブックを 2 本並べて読む）。
`read()` で足りるならそちらの方が速い。メモリが足りないほど大きいときに使う。

`sheet("…").iter_rows()` も同じ結果を返すが、`sheet()` を取る時点でブック全体を読み込む
（2 万行で約 8 秒・156MB）ので、大きなシートでは `excel.iter_rows("シート名")` を使う。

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
    for row in excel.iter_rows("Sheet1"):
        process(row)
```

## 保存とCOM

正常に `with` を抜けたときだけ自動保存します。例外終了、`read_only=True`、dry-run では保存しません。保存時は同じフォルダの一時ファイルへ書き、再度開けることとVBAが変化していないことを確認してから元ファイルを置き換えます。

```mermaid
flowchart TD
    exit["with を正常に抜ける／save()"] --> dirty{"変更があり、<br/>read_only でない？"}
    dirty -- いいえ --> keep
    dirty -- はい --> lost{"openpyxl で消えるものが<br/>元のブックにある？"}
    lost -- はい --> stop["ExcelError で止める<br/>（元ファイルは変えない）"]
    lost -- いいえ --> dry{"dry-run？"}
    dry -- はい --> log["ログだけ出す"]
    dry -- いいえ --> tmp["一時ファイルに保存"] --> check{"開き直せる？<br/>VBA が変わっていない？"}
    check -- はい --> replace["元ファイルと置き換える"]
    check -- いいえ --> fail["ExcelError で止める<br/>（元ファイルは変えない）"]
```

`ExcelTable.read()` はExcelテーブルの `ref` 内だけを読み、常に `Table` を返します。保存済みの数式キャッシュがない場合だけ内部でCOMへ切り替えます。キャッシュの有無にかかわらず再計算した値が必要なら `read(force_com=True)` を使います。シート全体を `Table` としてCOMで読む公開APIはありません。

`Excel(path)` はUNCパス（`\\server\share\...`）なら書き込み時だけ自動的にローカルコピーを使います（`local_copy=True` で強制、`local_copy=False` で無効化）。
ローカルコピーは一時フォルダに `comken_excel_*` という名前で作り、閉じるときに Excel が手放すのを最大10秒待って消します。
消せずに残ったものは、1日以上たってから次にローカルコピーを作るときに片付けます。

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

Python が書き換える表には `PY_` シートと `PY_T_` テーブルの接頭辞を付けます（接頭辞は自分で書きます）。既存のセル範囲を自動でテーブル化することはありません。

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

| `local_copy` | 渡す値 | 動き |
|---|---|---|
| `True` | `local_copy_threshold_mb=-1` | サイズに関係なく常にローカルコピー |
| `False` | `local_copy_threshold_mb=inf` | コピーしない |
| 未指定 | `ExcelCOMHandler` の既定 | 10 MB 超でコピー。**`__enter__` で一度だけ `UserWarning` を出す**（UNC パスでの事故を減らすため、`True` か `False` を明示する） |

- `engine="com"` で使える API と使えない API（使えないものは `TableError` で止まる。`Sheet` 系は openpyxl 前提のため）:

| 使える | 使えない |
|---|---|
| `read()`・`read_table()`・`list_sheets()`・`count_sheets()`・`last_row(sheet_name)`・`has_sheet(name)`・`excel.com_handler`（`run_macro` / `refresh_all` / `save_as` などの COM 固有 API への入口） | `sheet()`・`create_sheet()`・`find_sheet()`・`write()`・`replace_table()`・`append_table()`・`save()`・`run_macro()`・`convert_range_to_table()` |

- pywin32 が無い PC では `engine="com"` 自体を import 段階で使えない。openpyxl 経路は
  pywin32 非依存なので、普段は `engine="openpyxl"` のままで良い。

## 既存セル範囲をテーブル化（`convert_range_to_table`）

シート上に既に書き込まれている表を、そのセル値を保ったまま Excel テーブルに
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

次のどれかに当てはまると、テーブルにせずに止める。

| 止まる条件 | 例外 |
|---|---|
| 見出し行のセルが空 | `ExcelError` |
| 見出し行に重複がある | `ExcelError` |
| `table_name` が Excel の命名規則に合わない | `ExcelError` |
| 同名のテーブルが既にある | `ExcelError` |
| 範囲内に結合セルがある（見出し行より前の行はタイトルとして許す） | `InvalidTableInputError` |
| 範囲がシートの使用範囲の外 | `InvalidTableInputError` |
| データ行の途中に全セル空の行がある | `InvalidTableInputError`（行番号入り） |

- どのシートでも利用可能。接頭辞は補わない
  （指定された名前をそのまま使う）。
- `engine="com"` で呼ぶと `TableError`（openpyxl 経路のみ対応）。

## `with` 必須

`CSV` / `Excel` は**読み取り専用でも `with` 必須**。`with` を外れたインスタンスを触ると
`TableError` で停止する。`Excel` については、`with` を使わないとローカル作業
コピーが消されず残ってしまう実バグがあるため。

## 関連

- [README](../../README.md) — ライブラリ全体の概要
- 公開 API — 型ヒント付き署名・引数・戻り値・例外（`python tools\export_for_chat.py` で生成）

