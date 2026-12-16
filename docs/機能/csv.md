# CSV API

CSV は `CSV` クラスで開き、Excelと同じ `Table` を読み書きします。既定ではすべて文字列として読み、必要な列だけ `types` で変換します。

**読み取り専用でも `with` 必須**。`with` を外れたインスタンスを触ると `TableError` で停止する。

```python
from comken.toolbox.csv import CSV

with CSV("顧客.csv") as csv:
    table = csv.read()
    rows = [dict(row, 氏名=row["氏名"].strip()) for row in table]
    table.replace(rows)
```

`read_only=True` は読み取り専用です。通常の `with` 終了時に変更を保存し、例外終了、dry-run、読み取り専用では保存しません。途中で確定する場合は `csv.save()` を使います。

dry-run（`with dry_run():` か `CSV(..., dry_run=True)`）では保存せず、書くはずだった行数とパスを
`[DRY-RUN] CSV を保存（12 行）: …` / `[DRY-RUN] CSV に 3 行を追記: …` と INFO ログに出します（行の中身は出しません）。

`append()` は、無いファイルを新しく作りません（パスの書き間違いで別のファイルを作らないため）。
初めて作るときは `replace()` で書きます（`columns=` を渡したときだけは、その列で新しく作ります）。

引用符（`"`）の閉じ忘れなど、CSV の形が崩れているファイルは `CSVError` で止まり、行番号を知らせます。

CSVを連結する場合は、列名の集合が完全に同じ `Table` 同士だけを `table.concat(other)` で連結します。列の順番は異なっていても構いません。

## 文字コード

| | `encoding=` を省略したとき（既定） | `encoding=` を指定したとき |
|---|---|---|
| 読み込み | UTF-8 BOM 付き → BOM なし UTF-8 → CP932 の順で自動判定する | その codec で読む |
| 書き込み（既存ファイル） | **既存ファイルの文字コードを保つ**（人が Excel で開いて CP932 になったファイルに `append` / `replace` しても、CP932 のまま書き戻す） | その codec で書く |
| 書き込み（新規・中身が無い・ASCII だけで判定できない） | UTF-8 BOM 付き | その codec で書く |

- `CP932` / `sjis` などの表記ゆれは `comken.core.encoding.normalize_encoding` が
  `cp932` にそろえる（`csv.reader` 側の codec 名としてそのまま使える）。
- 保った文字コードで表せない文字を書き込もうとすると、`?` に
  黙って置換せず `InvalidTableInputError` で停止する。一時ファイルは
  `atomic_write` が片付けるので、**元のファイルは無傷で残る**。

## 追記は、ファイルの末尾へ書き足す

既存の CSV へ行を足す（`append`）とき、ファイルの中身を全件読んで書き直すと、行数に
比例して遅くなる（10,000 行で約 95 ms、40,000 行で約 370 ms）。次の条件に当てはまる
ファイルでは、**中身を読まず、確定のとき（`with` の終了、または `save()`）に末尾へ書き足す**。
時間は行数によらず一定（約 8 ms）で、既存の行は 1 バイトも書き換えない。

```mermaid
flowchart TD
    append["append()"] --> enc{"見出し行から文字コードが決まる？<br/>（BOM 付き UTF-8、または見出しに日本語がある UTF-8 / CP932）"}
    enc -- いいえ --> full["全件を読んで書き直す<br/>（一時ファイルに書いてから入れ替える）"]
    enc -- はい --> opt{"columns= と types= を指定していない？<br/>encoding= は省略か、ファイルと同じ？"}
    opt -- いいえ --> full
    opt -- はい --> tail["確定のとき末尾へ書き足す<br/>（既存の行は書き換えない・約 8 ms）"]
```

当てはまらないとき（見出しが ASCII だけで BOM も無いファイル、`types=` の指定、空のファイルなど）は、
従来どおり全件を読んで書き直す。ASCII だけのファイルを UTF-8 BOM 付きにそろえる約束を
守るため、全件を読まないと決められないものは、こちらに回す。

足すだけの経路では、書き込みの途中でプロセスが落ちると、行が途中まで残ることがある
（全件を書き直す経路は、一時ファイルへ書いてから入れ替えるので残らない）。次の追記のとき、
末尾が改行で終わっていなければ、改行を足してから書く。

追記のあとに `read()` / `iter_rows()` / `count()` / `replace()` を呼ぶと、その時点で初めて
ファイルを読む（足した行を含めた全件を返す）。

## ストリーム読み取り（大量データ）

```python
with CSV("big.csv") as csv_file:
    for row in csv_file.iter_rows():
        process(row)  # 1 行ずつ処理
```

数万行を超える CSV（**数万件以上を目安**）は `read()` ではなくこちらを使う。
`iter_rows()` はファイル全体をメモリに載せず、1 行ずつ `dict` で流す。
`encoding=None` の自動判定もファイル全体を読まずに、**先頭 1 MiB だけ**から
文字コードを推定する（`utf-8-sig` → `utf-8` → `cp932` の順）。
判定した文字コードで途中の行が読めなかったときは `CSVError`
（`encoding=` を指定してくださいという対処法を一緒に出す）。
列名は `read()` または `columns` 引数で先に取っておく（`iter_rows()`
の戻り値の dict から直接取れない）。

ヘッダーのない CSV は、`headers` ではなくほかの Table API と同じ `columns` で
列名を指定します。

```python
with CSV("ヘッダーなし.csv", columns=["顧客ID", "氏名"]) as csv:
    table = csv.read()
```

`columns` を省略した CSV は先頭行を列名として扱います。空の見出し、重複する見出し、
見出しとデータ行の列数不一致は、データを黙って補正せず専用例外で停止します。
0バイトまたは UTF-8 BOM だけのファイルも見出しがないため、`CSVError` で停止します。

## 関連

- [README](../../README.md) — ライブラリ全体の概要
- 公開 API — 型ヒント付き署名・引数・戻り値・例外（`python tools\export_for_chat.py` で生成）

