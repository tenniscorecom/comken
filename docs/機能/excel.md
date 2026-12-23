# Excel

[README（ドキュメントの入口）へ戻る](../../README.md)

Excel の表を `Table` で読み書きする。CSV と同じ `Table` なので、比較や転記の書き方は変わらない（[core「Table」](core.md#表データtable-よく使う操作)）。

```python
from comken.core.table import Table
from comken.toolbox.excel import Excel

table = Table(["顧客ID", "氏名"], [{"顧客ID": "001", "氏名": "山田"}])

with Excel("顧客.xlsx") as excel:
    excel.write("PY_顧客", "PY_T_顧客", table)      # 無ければ作り、あれば中身を置き換える

with Excel("顧客.xlsx", read_only=True) as excel:
    rows = excel.read_table("PY_T_顧客")            # テーブル名だけで読める
```

**読むだけでも `with` は必須。** 外で触ると `TableError` になる。正常に抜けたときだけ保存する。

## どれを使うか

| 場面 | 使うもの |
|---|---|
| ふつうの読み書き | `Excel(path)`（Excel が無くても動く・速い） |
| openpyxl では遅い、重いブックを**読むだけ** | `Excel(path, engine="com")` |
| パスワード付きで保存する・Power Query を更新する | [`ExcelCOMHandler`](windows.md#excelcomhandler) |
| Power Query・図形・スライサー・ボタンがあるブックを書き換える | `ExcelCOMHandler`（[理由](#保存)） |

マクロは `Excel.run_macro()` でも動かせる。ただし上のような物があるブックは、保存で止まる。

## 表を読み書きする

テーブル名はブックの中で重複しないので、**シート名は要らない**（新しく作る `write` だけ要る）。

| やりたいこと | 書き方 |
|---|---|
| 読む | `excel.read_table("顧客")` |
| 無ければ作り、あれば置き換える（**ふだんはこれ**） | `excel.write("PY_顧客", "PY_T_顧客", table)` |
| 中身を全部置き換える | `excel.replace_table("PY_T_顧客", table)` |
| 末尾に足す | `excel.append_table("PY_T_顧客", rows)` |
| 新しく作る（同名があれば止まる） | `create_sheet` と `create_table` |
| 今あるセル範囲をテーブルにする | `excel.convert_range_to_table("集計", range="A1:E100", table_name="集計")` |

### 名前の決まり

**Python が書き込む表は、シート `PY_`・テーブル `PY_T_` で始める。** ほかの仕組みや人が作った表に書き込まないため、違うと `ExcelError` で止まる。

- 接頭辞は自動で付かない。書いたとおりの名前になる
- **読むだけなら、どんな名前でもよい**（ODBC のクエリ、人が作った表）
- セルと書式は、どのシートにも書ける（帳票は `create_sheet("集計")` で作る）

### 書くときに止まるもの

- 表に無い列がある（綴り間違いの列を黙って捨てない）
- 数式を値で上書きする。上書きしてよいときだけ `allow_formula_overwrite=True`
- 別の表に重なる（行が増えて重なるときも）。1 シートに 1 つの表を基本にし、並べるときは `create_table(名前, table, "H1")` で位置を決める
- Excel がテーブル名に使えない形（先頭が数字、セル番地に見える形、空白や記号）

`convert_range_to_table` は、見出しの空欄・重複、結合セル、途中の空行などがあると、テーブルにせずに止まる。

## いろいろな読み方

| 読み方 | 範囲 |
|---|---|
| `excel.read_table("名前")` | テーブルの中だけ（外のタイトル行は混ざらない） |
| `excel.read("シート名", header_row=2)` | シート全体。見出しの行を指定できる |
| `sheet.read_range(...)` / `sheet.read_value("B2")` | 範囲 / 1 セル |
| `sheet.read_column("G")` | 1 列。同じ見出しの列が何本もあるとき |
| `excel.iter_rows("シート名")` | 1 行ずつ。メモリに載らないほど大きいとき |
| `sheet.read_formula("B2")` | 数式の文字列そのもの |

- **セルの型のまま返る**（数値は数値、空は `""`）。先頭ゼロの番号などは `types={"列": str}` を付ける
- **数式は計算結果を返す。** 計算結果が保存されていなければ、自動で Excel 本体（COM）を使って計算する。
  いつも計算し直すときは `force_com=True`
- シート名がファイルによって違うときは、`excel.find_sheet("Sheet1", "一覧")` が最初に見つかった名前を返す
- `sheet()` / `table()` の名前を省略できるのは、シート（テーブル）が 1 つだけのとき

### 大きなシート（`iter_rows`）

```python
with Excel("big.xlsx", read_only=True) as excel:   # read_only=True が必須
    for row in excel.iter_rows("Sheet1"):
        process(row)
```

**速さではなく、メモリのための読み方。** 2 万行 × 20 列で、`read()` は約 6 秒・34MB、`iter_rows()` は約 12 秒・4MB。

- 計算結果が保存されていない数式に当たると、`ExcelError` で止まる（COM には切り替わらない）
- `sheet("…").iter_rows()` は、先にブック全体を読み込んでしまう。`excel.iter_rows()` を使う

## 重いブックを COM で読む（`engine="com"`）

```python
with Excel("重い.xlsx", engine="com", local_copy=False) as excel:
    customers = excel.read_table("顧客")     # 書き方も返る値も、ふだんと同じ
```

- 使えるのは `read` / `read_table` / `list_sheets` / `count_sheets` / `last_row` / `has_sheet`。
  書き込みと `sheet()` は `TableError` になる。COM だけの操作は `excel.com_handler` から呼ぶ
- `local_copy` は `True` か `False` を書く。省略すると 10MB を超えるときだけコピーし、警告が 1 回出る
- pywin32 と Excel が要る

## 保存

`with` を正常に抜けたとき（か `save()`）に、一時ファイルへ書き、開き直せることと VBA が変わっていないことを確かめてから、元のファイルと置き換える。
例外で抜けたとき・`read_only=True`・dry-run では保存しない。

**次のものがあるブックは、保存せずに `ExcelError` で止まる**（元のファイルは変わらない。dry-run でも止まる）。openpyxl で保存すると、黙って消えるため。

- Power Query・外部データの接続
- 図形・テキストボックス（グラフと画像は残る）
- スライサー・タイムライン
- ボタンなどのフォームコントロール・ActiveX
- 画像（Pillow が入っていないときだけ）

こうしたブックに表を取り込みたいときは、別のブックに書き出し、そちらを Power Query で読み込む。

**共有フォルダのファイル（`\\server\...`）を書くときは、自動でローカルにコピーして作業する**（`local_copy=` で変えられる）。
作業中にほかの PC が同じブックを更新しても検出せず、上書きする。
