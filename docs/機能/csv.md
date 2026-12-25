# CSV

[README（ドキュメントの入口）へ戻る](../../README.md)

CSV を `Table` で読み書きする。**値はすべて文字列**で読み、必要な列だけ `types=` で変換する。

```python
from comken.toolbox.csv import CSV

with CSV("顧客.csv") as csv:
    table = csv.read()
    csv.replace([{**row, "氏名": row["氏名"].strip()} for row in table])   # 全部を書き直す

with CSV("ログ.csv") as csv:
    csv.append([{"日時": "2026-12-24", "結果": "成功"}])                    # 末尾に足す

with CSV("見出しなし.csv", columns=["顧客ID", "氏名"], read_only=True) as csv:
    table = csv.read()

with CSV("big.csv", read_only=True) as csv:                                 # 数万行を超えるとき
    for row in csv.iter_rows():
        ...
```

- **読むだけでも `with` は必須。** 正常に抜けたときに保存する。途中で確定するときは `save()`
- 例外で抜けたとき・`read_only=True`・dry-run では保存しない。dry-run では、書くはずだった行数とパスをログに出す
- **`append()` は、無いファイルを作らない**（パスの書き間違いに気づくため）。初めて作るときは `replace()`、または `columns=` を付ける
- `columns=` を付けても、1 行目が同じ列名なら見出しとして読む
- 見出しの空欄・重複、列数の違う行、引用符の閉じ忘れ、空のファイルは、補正せずに例外で止まる
- 列名の集まりが同じ表は `table.concat(other, ...)` でつなげる（列の順番は違ってよい）

## 文字コード

| | `encoding=` を省略（既定） | 指定したとき |
|---|---|---|
| 読む | UTF-8（BOM 付き・なし）→ CP932 の順で自動判定 | その文字コード |
| 今あるファイルに書く | **元の文字コードを保つ** | その文字コード |
| 新しく書く・英数字だけで判定できない | UTF-8 BOM 付き | その文字コード |

- `sjis` などの書き方の違いは、自動でそろえる
- 元の文字コードで書けない文字があると、`?` に変えずに `InvalidTableInputError` で止まる。元のファイルは変わらない

## 追記の速さと注意

見出しから文字コードが決まるファイル（BOM 付き、または見出しに日本語がある）は、中身を読まずに末尾へ書き足す（行数によらず約 8 ミリ秒）。
見出しが英数字だけ、`types=` / `columns=` を付けた、`encoding=` がファイルと違う、のどれかなら、全件を読んで書き直す（4 万行で約 370 ミリ秒）。

**書き足す途中でプロセスが落ちると、行が途中まで残ることがある。** 全件を書き直すほうは、一時ファイルから入れ替えるので残らない。
