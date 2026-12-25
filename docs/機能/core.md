# core（部品）

[README（ドキュメントの入口）へ戻る](../../README.md)

特定のアプリや外部サービスを触らない部品。引数・戻り値・例外の詳しい説明は docstring にあり、ここには使い方と注意だけを書く。
import の書き方は [Python 規約 3 章](../CONVENTIONS_PYTHON.md#3-import-の書き方)。

| したいこと | 使うもの |
|---|---|
| ファイルを移す・写す・探す・まとめる | [move_file / copy_file / find_dated_file / zip_folder](#ファイルを探す動かす) |
| 待つ・やり直す・時間を測る | [wait_until / wait_for_file / retry / Timer](#待つやり直す測る) |
| 文字をそろえる | [normalize / zero_pad / is_enabled_mark](#文字をそろえる) |
| 表を比べる・転記する・突き合わせる | [Table](#表データtable-よく使う操作) |
| 設定・前回の続き・ログ | [Config / State / Logger](#設定状態ログ実行モード) |

## ファイルを探す・動かす

### ファイルの移動・コピー（move_file / copy_file）

```python
from comken.core.files import copy_file, move_file

move_file("report.xlsx", r"C:\作業\output")            # フォルダの中へ移動
move_file("report.xlsx", r"C:\作業\output\売上.xlsx")   # 名前を変えて移動
copy_file("report.xlsx", r"C:\作業\backup")             # コピー
```

- **同じ名前のファイルは上書きする。** 途中で切れても、コピー先の前の中身は残る
- 行き先が既にあるフォルダならその中へ、それ以外はファイルのパスとみなす（親フォルダは自動で作る）
- **まだ無いフォルダの名前だけを渡すと、`FileNotFoundError` で止まる**（フォルダの作り忘れとみなす）
- dry-run ではログを出すだけ

### ファイル名の組み立て・検索

```python
from comken.core.dates import date_in_name, today
from comken.core.files import find_dated_file

f"売上レポート_{today():%Y%m%d}.xlsx"                 # → "売上レポート_20260711.xlsx"
date_in_name("売上_20260729.csv")                     # → datetime.date(2026, 7, 29)。無ければ None
find_dated_file(r"\\nas-server\share", "売上レポート.xlsx")   # 今日の日付が付いた 1 件。別の日は for_date=
```

**`find_dated_file` は名前の一部が合えば見つける。** `売上.csv` で探すと `売上明細_20260711.csv` も当たるので、
紛らわしい名前があるときは探す名前を長くする。無ければ `ComkenFileNotFoundError` で止まる。

### zip 圧縮・展開（zip_folder / zip_files / unzip）

```python
from comken.core.files import unzip, zip_files, zip_folder

zip_folder(r"C:\作業\reports")                       # → C:\作業\reports.zip
zip_files(["a.xlsx", "b.csv"], r"C:\作業\提出用.zip")
unzip(r"C:\作業\data.zip")                           # → C:\作業\data\ （日本語の名前も化けない）
```

**同じ名前の zip があれば、上書きせずに `FileExistsError` で止まる**（元のファイルを消したあとにまとめ直すと、前の中身を戻せないため）。
上書きしてよいときは、先に `delete_file(パス, missing_ok=True)` で消す。

---

## 待つ・やり直す・測る

### 待機（wait）

```python
from comken.core.wait import wait_for_file, wait_seconds, wait_until, wait_until_stable

wait_seconds(3)

# 条件が True になるまで待つ（既定: 最大 60 秒・1 秒間隔）。間に合わなければ False
ok = wait_until(lambda: Path(r"C:\作業\result.xlsx").exists())

# ファイルが置かれるのを待ち、書き終わるまで待つ
path = wait_for_file(r"\\server\share\input", "data_*.csv", timeout=60.0)   # 一番新しいもの
path = wait_until_stable(path)
```

- **他のシステムが置くファイルは、`wait_until_stable` まで待ってから読む。** 見つかった時点では書き込み途中のことがある
- `timeout` は 2 つの関数で別々に数える
- 時間内に来なければ `FileNotFoundError`、書き終わらなければ `TimeoutError`。監視するフォルダが無いときは待たずに止まる

### リトライ（retry）

```python
from comken.core.retry import retry

@retry()                     # 3 回まで試す（間隔 1 秒）。全部失敗したら最後の例外が出る
def download_report():
    ...

@retry(times=5, wait=2, on=(TimeoutError,))   # この例外のときだけやり直す
def read_shared_file():
    ...
```

### 処理時間の計測（Timer / measure）

| | `Timer` | `measure` |
|---|---|---|
| ログが出るとき | いつも（INFO） | `with comken.debug():` の中だけ（DEBUG） |
| 書き方 | `with Timer("名前"):` / `@Timer("名前")` | `@measure` |
| 使う場面 | どこが遅いかを普段から記録する | どの処理で止まったかを後から調べる |

```python
from comken.core.timer import Timer, measure

with Timer("CSV読み込み"):        # ログ: CSV読み込み: 3.21秒
    ...

@measure                         # ログ: 開始 と 完了（例外なら中断）の 2 行
def build_report():
    ...
```

`measure` は、秘密の値がログに載らないように関数名だけを出す。引数を見たいときは自分でログに出す。
付ける基準は [設計書「4. 設定と実行モード」](../ARCHITECTURE.md#4-設定と実行モード)。

---

## 文字をそろえる

```python
from comken.core.text import is_enabled_mark, normalize, zero_pad

normalize("ＡＢＣ１２３")   # → "ABC123"（全角英数 → 半角）
normalize("ｱｲｳ")           # → "アイウ"（半角カナ → 全角）
normalize(1000.0)           # → "1000"
zero_pad(1001.0, 10)        # → "0000001001"（空欄は空欄のまま）
is_enabled_mark("○")        # → True（有効・○・o・yes・1・on・はい・true。ほかは False）
```

- **`normalize` は比べるときの鍵にだけ使い、書き戻すデータには使わない**（元に戻せない変換のため）。
  `Table` の突合は、内部でこれを使う
- `is_enabled_mark` は管理表の「有効」列用。config.ini の値には使わない
- Excel のセルを日付にする `parse_cell_date` は [dates.md](dates.md#日付の計算)
- 貼り付けたパスの引用符は、`CSV` / `Excel` などが自動で外す（自分で外すときは `strip_wrapping_quotes`）

---

## 表データ（`Table`） — よく使う操作

```python
from comken.core.table import Table

table = Table(["ID", "氏名"], [{"ID": "001", "氏名": "山田"}, {"ID": "002", "氏名": "鈴木"}])

table[0]             # 1 行（dict のコピー。書き換えても table は変わらない）
len(table)           # 行数
table.to_rows()      # 全行を list[dict] で
for row in table:
    print(row["氏名"])
```

- **空の値は、いつも `""`。** `None` は `Table` に入れた時点で `""` になる。`types=` の変換関数にも `""` が渡る
- 型注釈は `from comken.core.types import Row, TypeMap, Value`（1 行・`types=` の対応表・セルの値）

### 突き合わせの共通の決まり

`diff` / `changes` / `transfer_from` / `match` / `lookup` で同じ。

- キーは `normalize` でそろえて比べる。CSV の `"1001"` と Excel の `1001` は同じとみなす
- **`"0001"` と `1` は一致しない。** 桁が違うキーは、先に `zero_pad` でそろえる
- キーが空の行は突き合わせない（何行あってもエラーにしない）
- **キーが重複していたら `TableDuplicateKeyError` で止まる**（黙って後の行を使わない）。
  例外は `match` の左の表と、履歴を比べる `changes`

### データ比較（Table.diff / Table.changes）

```python
result = yesterday.diff(today, key="社員番号")
result.added      # today にだけある行
result.removed    # yesterday にだけある行
result.changed    # 変わったセル（1 行 = 1 セル。列は キー / 列 / 変更前 / 変更後）

# 1 つの表に履歴が並んでいるとき。社員番号ごとに、時刻の順で隣り合う行を比べる
changed = history.changes(key="社員番号", order_by="変更時刻")
```

`order_by` を省くと表の並び順のまま比べる。時刻の順に並んでいないと間違えるので、省かない方が安全。

### `Table.transfer_from()`（転記）

```python
result = destination.transfer_from(
    source,
    mapping={"取引先": "顧客名", "金額": "請求額"},   # 転記元の列 → 転記先の列
    read_key="注文番号", write_key="注文番号",
    where=lambda read_row, write_row: read_row["金額"] > 0,   # 省略できる。True の組だけ転記する
)
result.table              # 転記したあとの新しい表（元の 2 つの表は変わらない）
result.only_in_read       # 転記先に無かった行
result.only_in_write      # 転記元に無かった行
result.matched_count      # キーが一致した組の数
result.transferred_count  # 実際に転記した組の数
```

- 転記先に無かった行を足すときは `result.table.append(...)`
- 転記元に同じキーの行が複数あるとき（明細など）は、先に `group_by()` で 1 行にまとめる
- 転記した値には、転記先の列の `types=` の変換を 1 回かける。`types=` が無ければ型は変えない

### `Table.match()`（突合して、一致・不一致に分ける）

```python
result = sales.match(customers, key="顧客ID", other_key="ID")
result.matched     # 売上の列 + 顧客マスタの列（ID を除く）
result.only_self   # 顧客マスタに無い売上の行
result.only_other  # 売上が 1 件も無い顧客の行
```

左（`sales`）のキーは重複してよい。キー以外に同じ名前の列があると `TableError` になるので、`select()` で外すか名前を変える。

### pandas で分析する

pandas が入っている PC だけで使える（業務のツールは `Table` のままでよい）。

```python
df = table.to_dataframe()
summary = df.groupby("支店")["金額"].sum().reset_index()   # reset_index() で支店を列に戻す
result = Table.from_dataframe(summary)
```

- 空欄は `to_dataframe()` では `""` のまま、`from_dataframe()` では `NaN` を `""` に戻す。
  空欄のある列は `pd.to_numeric(df["金額"])` で数にしてから計算する
- 空欄のある整数の列は、pandas の中で `5.0` のような小数になる。整数に戻す列は `types=` で指定する
- `reset_index()` を忘れると `TableError` で止まる

### `Table.lookup()`（マスタから値を引く辞書）

```python
days_by_company = masters.lookup("工事委託会社", "日数")
days = days_by_company.get(normalize(row["工事委託会社"]))  # 引く側も normalize する。無ければ None
```

### 列を足す・列名を変える・重複を除く・縦につなぐ

```python
priced = table.add_column("単価", lambda row: row["金額"] / row["数量"])   # 右端に足す
with_ids = table.add_column("SalesforceID", record_ids)                  # 行の順に並んだ list でもよい
renamed = table.rename({"注文番号": "受注番号"})       # 書かなかった列はそのまま
one_each = table.drop_duplicates("顧客ID")            # 最初の 1 行だけ残す。列は複数でもよい
latest = table.sort_by("日付", desc=True).drop_duplicates("顧客ID")   # 一番新しい行を残す
year = april.concat(may, june)                        # 列名の集まりが同じ表を、いくつでも
```

- どれも新しい `Table` を返す
- `add_column()` は、同じ名前の列がもうあれば `TableError`。置く場所を変えるなら `select()` で並べる
- `drop_duplicates()` は、数値の `1001` と文字の `"1001"` を同じとみなす。キーが全部空の行は残す

### `Table.map_column()` と `Table.sort_by()`

```python
padded = table.map_column("顧客ID", lambda value: zero_pad(value, 10))
ranking = summary.sort_by("金額合計", desc=True)     # 大きい順
by_branch = sales.sort_by("支店", "日付")             # 支店ごとに、日付の順
```

- どちらも新しい `Table` を返す
- `sort_by` の空欄は、いつも最後になる。文字列と数値が混ざった列は `TableError`。文字列は文字コードの順

---

## 設定・状態・ログ・実行モード

設計の理由は [設計書「4. 設定と実行モード」](../ARCHITECTURE.md#4-設定と実行モード)。

### 実行モード（デバッグ / dry-run）

```python
import comken

with comken.dry_run():    # 書き込み・送信をせず、内容だけ [DRY-RUN] 付きでログに出す
    run()

with comken.debug():      # @measure のログを出す
    run()
```

comken の関数は自分で dry-run を見る。利用側で外部に影響する処理を書くときは `comken.runtime.is_dry_run()` で分ける。
バージョンは `comken.__version__`。

### Config

何を config.ini に書くか・セクションの名前は [規約 5 章](../CONVENTIONS.md#5-configini-の書き方)。

```python
from comken import config

path = config.FILES.INPUT_FOLDER / "支店A.csv"   # カレントの config.ini を、最初の 1 回だけ読む
```

別の場所の config.ini は `Config(パス)`（`comken.core.config`）で読む。

| config.ini に書いた値 | Python での型 |
|---|---|
| `true` / `false` | bool（**`yes`・`on`・`1` は bool にならない**） |
| `[支店A, 支店B]` | 文字列のリスト。**1 件でも `[ ]` で囲む** |
| キー名が `_FOLDER` / `_PATH` で終わる値、`/` か `\` を含む値 | `Path`（config.ini の場所が基準。URL は文字列） |
| 数字 | int / float（`0521234567` のように 0 で始まるものは文字列） |
| 空 | `""` |

初めて読むと、補完用の `typings/comken/` が作られる。手で編集せず、`.gitignore` に入れる。

**列の対応は config.ini に書かず、使うファイルの先頭に、見出しの名前で書く。** 列記号（`X` / `AB`）で書くと、
列が挿入されたときに黙ってずれる。

### State

前回どこまで処理したかなど、プログラムが次回へ持ち越す値を `state.ini` に置く。

```python
from comken.core.state import State

state = State()                        # 実行フォルダの state.ini。無ければ空で始まる
position = state.get("POSITION", 0)    # 既定値を指定できる
state.set("LAST_FILE", "data.csv")     # その場で保存（dry-run 中は保存しない）
```

壊れた `state.ini` は、続きの位置を失わないようにエラーで止まる。

### Logger

`main.py` で 1 回だけ、どちらかを呼ぶ。`src/` では `logging.getLogger(__name__)` を使うだけ。

| 動かし方 | 呼ぶもの | 出力先 |
|---|---|---|
| 社内の RPA 基盤 | `setup_logging(Backoffice)`（`comken.core.logger`。環境のクラスを渡す） | 環境クラスの `LOG_ROOT` の下 |
| 手元で単体 | `comken_logger.setup_local_logging()`（`from comken import comken_logger`） | コンソールと `logs/local-YYYY-MM-DD.log` |

二重に呼んだときの動きと `LOG_ROOT` の決まりは [HISTORY](../HISTORY.md#9-ロギング)。
