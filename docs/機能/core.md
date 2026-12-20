# core（部品）

[README（ドキュメントの入口）へ戻る](../../README.md)

名前を `__all__` で公開している **いちばん浅い** パッケージ・モジュールから取る部品の説明です
（[CONVENTIONS_PYTHON.md §3](../CONVENTIONS_PYTHON.md#3-import-の書き方)）。
`comken` 直下にあるものは `from comken import X`、それ以外は
`from comken.core.dates import today` / `from comken.core.table import Table` /
`from comken.core.timer import Timer` のように書く。
**特定のアプリや外部サービスを触らない**ものだけがここに入る
（Excel・CSV・ブラウザなどは `comken.toolbox`、Windows のフォルダ取得は [Windows 操作](windows.md)）。

公開している名前の一覧は `python tools/export_for_chat.py` が作る
`docs/自動生成/API.md` にある。**引数・戻り値・例外の詳しい説明は各関数の docstring を参照する**
（この文書は使い方と注意だけを書く）。

## ファイルを探す・動かす

### ファイルの移動・コピー（move_file / copy_file）

shutil を知らなくても使えるラッパー。ルールは
「**dst が既存フォルダならその中へ、それ以外はファイルパス扱い（親フォルダ自動作成）、同名は上書き**」。

```python
from comken.core.files import copy_file, move_file

move_file("report.xlsx", r"C:\作業\output")            # フォルダの中へ移動
move_file("report.xlsx", r"C:\作業\output\売上.xlsx")   # 名前を変えて移動
copy_file("report.xlsx", r"C:\作業\backup")             # コピー（元ファイルは残る）
# 返り値は移動・コピー後の Path
```

守っているルール:

- **移動元（コピー元）が無ければ `FileNotFoundError`。** 移動先のフォルダは作らない
- **移動先が無いのに拡張子も無く、元には拡張子があるときは止まる。**
  フォルダ名をそのまま渡したものと考えられるため（`FileNotFoundError`）
- **コピーは一時ファイルへ書いてから置き換える。** 途中で切れても、コピー先の前の中身が残る
- **元と同じファイルを指定したときは何もしない**（返り値だけ返す）
- **別ドライブ（例: C:\\ → D:\\）へ移動するときはコピーしてから元を消す。**
  元を開いている場合は、移動先に触れずに止まる
- dry-run ではログを出すだけで、移動もコピーもしない


### ファイル名の組み立て・検索

```python
from comken.core.dates import date_in_name, today
from comken.core.files import find_dated_file

FOLDER = r"\\nas-server\share"

# 今日の日付付きファイル名を組み立てる。f-string と ``Path.with_stem()`` のどちらか。
# 拡張子は **名前の文字列に含めて** 書く（引数 ext / extension は廃止）
f"売上レポート_{today():%Y%m%d}.xlsx"           # → "売上レポート_20260711.xlsx"
# 拡張子なしの名前は FileSuffixMissingError で止める（黙って ".xlsx" は付けない）

# ファイル名に含まれる最初の日付を取得（なければ None）
file_date = date_in_name("売上_20260729.csv")            # → datetime.date(2026, 7, 29)

# 名前を含み、ファイル名の日付が対象日（省略時=今日）のファイルを 1 件返す。
# 探す名前には拡張子を含める
path = find_dated_file(FOLDER, "売上レポート.xlsx")       # → 売上レポート_20260711.xlsx など
```

> 判定は「同じ拡張子（大文字小文字は区別しない）で、`name` の拡張子を除いた本体部分が
> ファイル名の本体部分に **含まれている**（部分一致）」。日付の位置・書式は問わない。
> そのため `売上.csv` を探すと `売上明細_20260711.csv` も対象になる。
> 紛らわしい名前が同じフォルダにある場合は、探したい名前を長くする
> （`売上明細.csv` を探すなど）。別の日を探すときは `for_date=` を渡す。
> 見つからないときは `ComkenFileNotFoundError` で止まる。

### データ比較（Table.diff / Table.changes）

CSV・Excel から読んだ行（辞書）同士の差分を取る。for ループは自分で書かなくてよい。
**CSV の文字列と Excel の数値は同一視される**（`"1000"` と `1000` は差分にならない）ので、
CSV ↔ Excel をまたいだ比較にそのまま使える。空は `Table` に入れる時点で `""` にそろうので、
空セルの `None` と `""` も同じ扱いになる。

#### 表どうし（`Table.diff(other, key=...)`）

「昨日の表」と「今日の表」をキー列で突合し、追加・削除・変更を一度に取る。

```python
from comken.toolbox.csv import CSV

with CSV("昨日.csv") as csv_file:
    yesterday = csv_file.read()  # Table が返る
with CSV("今日.csv") as csv_file:
    today = csv_file.read()

result = yesterday.diff(today, key="社員番号")
result.added    # → today にだけある行（Table）
result.removed  # → yesterday にだけある行（Table）
result.changed  # → 値が変わったセル（Table。1 行 = 1 セルの変更）
```

`changed` の列は「キー列 / 列 / 変更前 / 変更後」で、1 つの行で 2 列が変われば 2 行になる。
キー列の値は正規化後の文字列（`"001"`）。行まるごとが必要なら元の表を
`yesterday.index("社員番号")` で引く。キー列の名前が `列` / `変更前` / `変更後` と
重なっていると `TableError`。

**3 つとも `Table` なので `filter` / `select` / `count` などの Table 標準の操作が使える。**

**空キー（`normalize` 後に `""`。`None`・空白だけを含む）は突合しない。**
self の空キー行は `removed`、other の空キー行は `added` に、**元表の行順で**入る。
空でないキーの重複は `TableDuplicateKeyError`（`Table.index()` と同じ例外）で止め、
**黙って後の行で上書きはしない。** 空キーの行は重複検査の対象外なので、
Excel の ID が空欄の行が複数あるケースを自然に受け流せる。
**空キーの行は `Table.changes()` / `Table.transfer_from()` / `Table.match()` でも
同じ扱い**（突合の対象外、重複検査の対象外）になる。

#### 同じ表の中の履歴（`Table.changes(key=..., order_by=...)`）

社員番号ごとに履歴が並んでいるとき、`order_by`（変更時刻など）で
昇順に並べてから隣り合う行を比べる。変更時刻が時系列順でないと誤判定になるので
`order_by` は省略しない方が安全。省略すると表の並び順のまま比べる（入力順を信用する場合）。
比較する列から `key` と `order_by` の列は除く（変更時刻は毎回違うので、
含めると全部が「変わった」になる）。

```python
history = Table(
    ["社員番号", "変更時刻", "部署", "役職"],
    [
        {"社員番号": "1001", "変更時刻": "2026-09-03", "部署": "総務", "役職": "主任"},
        {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業", "役職": "一般"},
        {"社員番号": "1001", "変更時刻": "2026-09-02", "部署": "営業", "役職": "主任"},
    ],
)

changed = history.changes(key="社員番号", order_by="変更時刻")
# Table.diff() の changed と同じ形（1 行 = 1 セルの変更）。変更時刻は変更後の行のもの
# 社員番号 | 変更時刻   | 列   | 変更前 | 変更後
# 1001     | 2026-09-02 | 役職 | 一般   | 主任
# 1001     | 2026-09-03 | 部署 | 営業   | 総務
```

`order_by` の列に空（`""`）の行がある、または値の型が混ざって
いて比較できない（`TypeError`）ときは `TableError` で止める。
空キーの行は対象外のうえ、`order_by` が空でもエラーにしない（`Table.diff()` と同じ規則）。

### 待機（wait）

`time.sleep` の代わりに単位を明示して書ける。「条件が満たされるまで待つ」もループ不要。

```python
from comken.core.wait import wait_seconds
from comken.core.wait import wait_until

wait_seconds(3)     # 3秒待つ
wait_seconds(0.5)   # 0.5秒待つ

# 条件が True になるまで待つ（デフォルト: 最大60秒・1秒間隔）
ok = wait_until(lambda: Path(r"C:\作業\result.xlsx").exists())
if not ok:
    raise TimeoutError("ファイルが生成されませんでした")
```

タイムアウトと間隔は `timeout=` / `interval=` で変えられる。

### セル値→日付（parse_cell_date）

Excel の日付列を `datetime.date` に揃えて返す関数。使い方は
[dates.md「日付の計算」](dates.md#日付の計算)を参照。

### テキスト正規化（normalize / remove_spaces）

業務データによくある表記揺れ（全角英数・半角カナ・全角スペース）を揃える。
**`Table.diff()` と `Table.transfer_from()` は、キー・値を比べるときに、内部でこの `normalize` を使う**
（`"1001"` と `1001.0`、`Ａ１` と `A1`、前後の空白の違いは同じとみなす）。
自分で突合するときも、この関数でそろえてから比べると「見た目は同じなのに一致しない」
問題を防げる。

元に戻せない変換（NFKC）なので、**書き戻すデータには使わず、比べるときの鍵にだけ使う**。
Python の中の文字は NFKC にそろえる方針で、Excel の `ASC` / `JIS` 関数とは別の変換。

```python
from comken.core.text import normalize, remove_spaces

normalize("ＡＢＣ１２３")          # → "ABC123"（全角英数 → 半角）
normalize("ｱｲｳ")                  # → "アイウ"（半角カナ → 全角）
normalize(1000.0)                  # → "1000"（整数値の小数は整数に）

# 前後のスペース除去は組み込みの str.strip() を使う（全角スペース U+3000 も取れる）
"　山田　太郎　".strip()           # → "山田　太郎"
```

### 引用符の除去（`strip_wrapping_quotes`）

Windows の「パスのコピー」は `"C:\作業\data.csv"` のように引用符付きで貼り付けられる。
`strip_wrapping_quotes` はその引用符の 1 組だけ外す（対になっていない値はそのまま返す）。
`CSV` / `Excel` / `FileBase` は文字列のパスを自動で外して `Path` にする。

### 管理表セルの真偽判定（`is_enabled_mark`）

Excel / CSV の管理表の「有効」列の値を 1 か所で判定する
（`soql-collector` やダウンローダーが重複していた ``"○"`` / ``"有効"`` / ``"yes"`` の判定を
1 箇所にまとめるためのもの）。

```python
from comken.core.text import is_enabled_mark

is_enabled_mark("有効")      # → True
is_enabled_mark("○")         # → True
is_enabled_mark("1")         # → True（Excel セルでは文字列として来る）
is_enabled_mark("無効")      # → False
```

真とみなす語（前後の半角・全角空白を除き、大文字小文字は区別しない）:
`有効` / `○` / `o` / `yes` / `1` / `on` / `はい` / `true`。
`bool` がそのまま来たら `bool` を返し、 `int` は `1` だけ True。
それ以外（空文字 / `×` / `無効` / `None` など）は False。

> **config.ini の ``bool`` 変換は変えない。** `is_true_word("1") is False`
> のまま（config.ini の `1` を bool にすると整数 `1` と区別できなくなる
> ため）。「○/×」運用を続ける管理表側でだけ `is_enabled_mark` を使う。

### リトライ（retry）

一時的な失敗（クリックが要素に遮られた、ネットワークが一瞬切れた等）を自動でやり直す。
3回まで試して，全部失敗したら最後の例外が出る。

```python
from comken.core.retry import retry

@retry()                     # 3回まで試す（間隔1秒）。全部失敗なら最後の例外が出る
def download_report():
    ...

# 対象の例外を絞る（それ以外は即座にエラー）
from selenium.common.exceptions import ElementClickInterceptedException

@retry(times=5, wait=2, on=(ElementClickInterceptedException,))
def click_submit():
    page.click(page.SUBMIT_BTN)
```

### 処理時間の計測（Timer）

「どこが遅いのか」を調べる。結果は INFO ログに出る。

```python
from comken.core.timer import Timer

with Timer("CSV読み込み"), CSV("data.csv") as csv_file:
    rows = csv_file.read()
# ログ: CSV読み込み: 3.21秒

@Timer("売上集計")            # デコレータでも使える
def aggregate():
    ...

# ログ文言は message、経過時間の書式は time_format で変える
# （time_format は datetime.strftime と同じ書き方。経過秒は整数秒に四捨五入してから整形する）
with Timer("CSV読み込み", message="{elapsed} [{name}]", time_format="%H:%M:%S"):
    ...
# ログ: 00:00:03 [CSV読み込み]
```

### デバッグ用 measure（`comken.debug()` 中だけログ）

| | `Timer` | `measure` |
|---|---|---|
| ログが出るとき | **いつも** | `with comken.debug():` の中だけ |
| ログのレベル | INFO | DEBUG |
| 書き方 | `with Timer("名前"):` / `@Timer("名前")` | `@measure` |
| 使う場面 | どこが遅いかを普段から記録する | 止まったときに、どこで止まったかを後から調べる |

```python
from comken.core.timer import measure

@measure
def build_report():
    ...
```

ログは関数ごとに「開始」と「完了 ○.○○○秒」（例外時は「中断」）の2行になる。
`measure` は**関数名（qualname）だけ**をログに出す。引数・戻り値は出さない
（DPAPI のトークン・client_secret・パスワードを扱うため、汎用デコレータが
自動で引数を出す形になっていると、いつか秘密の値がログへ載る危険があるため）。
「どのファイルで止まったか」を知りたいときは、呼び出し側がログに出す。
`@measure` を付ける基準は[**設計書「4. 設定と実行モード」**](../ARCHITECTURE.md#4-設定と実行モード)を参照。

### ファイル出現待ち（wait_for_file）

共有サーバーから CSV が落ちるのを待つ「RPA 基盤がファイルを置くのを待つ」を 1 関数で済ませる。

```python
from comken.core.wait import wait_for_file

path = wait_for_file(
    folder=r"\\server\\share\\input",
    name_pattern="data_*.csv",
    timeout=60.0,        # 最大待機秒数 (既定 60 秒)
    poll_interval=1.0,   # 再検索間隔 (既定 1 秒)
)
# → 見つかったファイルのうち mtime が最新の Path を返す
```

失敗の理由は 2 つに分かれる。**どちらなのかがメッセージで分かる。**

| 状況 | 例外 | いつ |
|---|---|---|
| ファイルが `timeout` 秒来なかった | `FileNotFoundError`（ファイル名を出す） | `timeout` 後 |
| 監視するフォルダが無い | `FileNotFoundError`（「監視するフォルダがありません」） | **待たずに即座** |
| `folder` にファイルを渡した | `NotADirectoryError` | 待たずに即座 |

### 書き込み完了待ち（wait_until_stable / stable_for）

ファイルが「存在する」ことと「書き終わっている」ことは別（作成直後のファイルは
書き込み途中でも `is_file()` が True になる）。共有サーバーへ他システムが置くファイルを
読むときは、書き込み完了まで待つ。

```python
from comken.core.wait import wait_for_file, wait_until_stable

# 見つけたら、そのまま完了まで待つ
path = wait_for_file(folder, "data_*.csv")
path = wait_until_stable(path)

# すでにパスが分かっているとき
path = wait_until_stable(r"\\server\share\in\data.csv", stable_for=2.0)
```

サイズと更新時刻を見て、`stable_for` 秒どちらも変わらなければ書き終わったとみなす。
`timeout` は **`wait_for_file` と `wait_until_stable` で別々に指定する**
（後者に合算されることはない）。

| 状況 | 例外 |
|---|---|
| ファイルが無い / 待っている間に消えた | `FileNotFoundError` |
| ファイルは有るが `timeout` までに書き終わらない | `TimeoutError` |

`find_dated_file()` は1 回探すだけなので「無ければ待つ」は `wait_for_file()` を使う。

### zip 圧縮・展開（zip_folder / zip_files / unzip）

Windows のエクスプローラーで作られた zip（日本語ファイル名）も文字化けせず展開できる。

```python
from comken.core.files import unzip, zip_files, zip_folder

zip_folder(r"C:\作業\reports")                       # → C:\作業\reports.zip
zip_files(["a.xlsx", "b.csv"], r"C:\作業\提出用.zip")
unzip(r"C:\作業\data.zip")                           # → C:\作業\data\ に展開
```

`zip_folder` / `zip_files` は、**同じ名前の zip があれば上書きせずに `FileExistsError` で止める**。
「月ごとにまとめてから元のファイルを消す」流れで遅れて届いた分をまとめ直すと前の中身が
消えて戻せないため。上書きしてよいときは、先に `delete_file(パス, missing_ok=True)` で消す。

---

## 表データ（`Table`） — よく使う操作

### 空の値は `""`（`None` は持たない）

`Table` に入れた値のうち `None` は **空文字 `""` にそろう**（`Table(...)`、`append`、
`CSV` / Excel / Access / Salesforce から読んだ値のどれでも同じ）。
CSV は空欄が `""`、Excel / Access は空が `None` で返ってくるので、`Table` の入口で1回だけ
そろえて、「`None` と `""` のどちらで来るか」を利用側は気にしなくてよい。
`types=` の変換関数が受け取る値も `None` ではなく `""` になる。

表全体は `Table`、1 行は `Row`（実体は `dict[str, Any]` の別名）です。`table[n]` /
`for row in table` / `to_rows()` など、行を返すものの注釈は `Row` で、型の名前が表と行で
分かれている（実行時の動作は `dict` のまま）。共通の型は `comken.core.types` から
1 行で import します。

```python
from comken.core.types import Row, TypeMap, Value

def total(rows: list[Row]) -> int: ...       # 表の 1 行
cells: dict[str, Value] = {"金額": 1000}      # セルの値（str / int / float / bool / datetime）
converters: TypeMap = {"金額": int}           # types= に渡す「列名 → 変換する関数」
```

```python
from comken.core.table import Table

table = Table(["ID", "氏名"], [{"ID": "001", "氏名": "山田"}, {"ID": "002", "氏名": "鈴木"}])

# 添字で行を取る（**コピー**なので書き換えても Table は変わらない）
row = table[0]               # → {"ID": "001", "氏名": "山田"}
row["氏名"] = "変更"          # table[0] は変わらない

# 全行を回す（イテレータもコピーを返す）
for row in table:
    print(row["氏名"])

# 行数
len(table)                   # → 2

# 全行を list[dict] で取り出す（コピー）
rows = table.to_rows()
```

`Table.transfer_from()` の `result.only_in_read` / `result.only_in_write` はどちらも入力のコピーの
`Table`。`result.table` に `append()` して新規行として追加できる。

### `Table.transfer_from()`（転記）

転記はメソッド ``Table.transfer_from()`` 1 回の呼び出しで済ませる。別に ``transfer`` を import
しなくても ``Table`` から直接呼べ、``excel_table.transfer_from(csv_table, ...)``
と書けて「Excel の表が CSV の表から転記を受ける」と向きが読める。
**Excel の読み取りは接頭辞が無くてもできる**（ODBC や人が作った表を読むときは
``Excel.read_table("クエリ1")``）。接頭辞が要るのは Python が書き換えるときだけ。
戻り値は `TransferResult`。**入力の ``read`` / ``write`` は変更しない**。
保存は CSV / Excel の ``with`` を正常終了した時に行う。

```python
from comken.core.table import Table

result = destination.transfer_from(
    source,
    mapping={"取引先": "顧客名", "金額": "請求額"},
    read_key="注文番号", write_key="注文番号",
)
result.table              # 転記後の write（同じ列・同じ行順・同じ行数の新しい Table）
result.only_in_read       # write に対応が無い read の行
result.only_in_write      # read に対応が無い write の行
result.matched_count      # キーが一致した組の数
result.transferred_count  # そのうち実際に転記した組の数
```

**``where=`` で追加の条件を指定できる**。呼び出し側は判定だけ書く
（行を直す処理は書かない。ログは可）。`Callable[[Row, Row], bool]` で
`True` のときだけ転記する。受け取るのは `Row` のコピー（書き換えても
結果にも入力にも影響しない）。`where` は matched な組に 1 回だけ呼ばれ、
転記されなかった組は `matched_count` には入るが `transferred_count` と
`only_in_*` には入らない。

```python
result = destination.transfer_from(
    source, mapping,
    read_key="注文番号", write_key="注文番号",
    where=lambda read_row, write_row: read_row["金額"] > 0,
)
```

**未一致の行は ``result.only_in_read`` / ``result.only_in_write`` に取り出される**。
それぞれ `Table` なので、`result.table.append(...)` で新規行として追加する、
`Table.filter()` で条件に合う行だけ残す、という操作がそのまま使える。

**キーは ``normalize`` でそろえてから比べる**（``Table.diff()`` と同じ規則）。突合に使うだけで、
転記するデータは変えない（``write.types`` の変換だけは 1 回かける）。

**正規化後のキーが重複していたら ``TableDuplicateKeyError``**（`read` 側・`write` 側のどちらも）。
どの行が勝つかを黙って決めて上書きしてしまうのを防ぐため。

**1 対多は事前に ``group_by()`` で 1 行にまとめてから渡す**。`read` 側に同じキーの行が複数
ある場合（明細など）は、``group_by()`` で合計などを出してから `read` に渡す。
`Table.transfer_from()` 自身は集約をしない。

**転記した値には、転記先列の ``types=`` の変換を 1 回かける**（CSV の ``"1000"`` が文字列のまま
`int` 列に入るのを防ぐため）。転記しなかった行・列には変換をかけない。転記先の列に
``types=`` が無ければ変換しない（型は推測しない）。変換できない値は ``TableError``。

**セルの値は ``str`` / ``int`` / ``float`` / ``bool`` / ``datetime`` などの不変の値であること**
を前提とする（変更可能な値をセルに入れた場合、浅いコピーの共有は保証しない）。

### `Table.match()`（突合して、一致・不一致に分ける）

「A の表の顧客ID と B の表の ID で、合っているもの・合っていないもの」を 1 回で取る。
`transfer_from()` と違い、一致した行に相手の列を **右に足した表** を作る
（明細に顧客マスタの列を付ける、のような使い方）。

```python
result = sales.match(customers, key="顧客ID", other_key="ID")
result.matched     # 売上の列 + 顧客マスタの列（ID を除く）
result.only_self   # 顧客マスタに無い売上の行
result.only_other  # 売上が 1 件も無い顧客の行
```

- キーは `diff()` / `transfer_from()` と同じく `normalize` でそろえてから比べる。複合キーは列名のリスト
- `other_key` を省くと `key` と同じ名前の列を使う
- `self`（左）の重複キーは許す。`other`（右）の重複キーは `TableDuplicateKeyError`
- キー列以外に同じ名前の列が両方にあると `TableError`。`other.select(...)` で外す
  （`aliases={...}` で名前を変えられる）

### `Table.lookup()`（マスタから値を引く辞書）

マスタの「キー列 → 値列」を辞書にする。明細 1 行ずつマスタを引くときに使う。

```python
from comken.core.text import normalize

days_by_company = masters.lookup("工事委託会社", "日数")
days = days_by_company.get(normalize(row["工事委託会社"]))  # マスタに無ければ None
```

- キーは `normalize` でそろえる（数値の `1001` も `"1001"`）。引く側も `normalize` した値で引く
- 空キーの行は入れない。空でないキーが重複していたら `TableDuplicateKeyError`

### `Table.map_column()` と `zero_pad`（列の値をまとめて変える）

列の全セルに関数をかけた新しい `Table` を返す。行を `for` で回して `replace()` し直す必要がない。

```python
from comken.core.text import zero_pad

doubled = table.map_column("金額", lambda value: value * 2)
padded = table.map_column("顧客ID", lambda value: zero_pad(value, 10))  # 1001.0 → "0000001001"
```

- `"0001"` と `1` は `normalize` しても一致しないので、桁の違うキーは `match()` の前に `zero_pad` でそろえる
- `zero_pad` は空欄を空欄のまま返す（`"0000000000"` という別のキーにしない）
- 関数がエラーになったら `TableError`（何件目・列名・値が出る）。関数が `None` を返したら `""`

### `Table.sort_by()`（並べ替え）

列の値で並べ替えた新しい `Table` を返す。元の `Table` は変えない。

```python
ranking = summary.sort_by("金額合計", desc=True)     # 大きい順
by_branch = sales.sort_by("支店", "日付")             # 支店ごとに、日付の順
```

- **空欄（`""` / `None`）は、小さい順でも大きい順でも最後**。Excel から読んだ整数の列に
  空欄があると、組み込みの `sorted()` は `TypeError` で止まる
- 複数の列は左が優先。`desc=True` は渡した列すべてを大きい順にする。同じ値の行は元の順のまま
- 空でない値に型が混ざる（文字列の `"100"` と数値の `100`）と `TableError`。`map_column` で型をそろえる
- 文字列は文字コードの順（Excel の五十音順とは違う）

---

## 設定・状態・ログ・実行モード

### 実行モード（バージョン / デバッグ / dry-run）

実行モードの切り替えは **`with dry_run():` / `with debug():` の context manager**。
**設計上の理由**（`config.ini` を読まない理由・旧 `[RUN]` セクションの廃止経緯など）は
[**設計書「4. 設定と実行モード」**](../ARCHITECTURE.md#4-設定と実行モード)を参照。

```python
import comken

comken.__version__        # → "3.3.0"

# デバッグモード: `with debug():` ブロック内でのみ @measure が DEBUG ログを出す。
with comken.debug():
    run()

# dry-run モード: 外部に影響する操作を実行せず、内容だけ [DRY-RUN] 付きで INFO ログに出す
with comken.dry_run():
    run()
```

comken の関数（ファイル操作・Excel・CSV・State など）は自分で dry-run を見る。利用側が
外部に影響する処理を書くときや、「完了」のログを分けたいときは
`from comken.runtime import is_dry_run` で分岐してよい:

```python
logger.info("%s: %d 件", "試運転（書き込みなし）" if is_dry_run() else "取り込み完了", count)
```

---

### Config

`config.ini` を `config.SECTION.KEY` の形式で読み込む。人が書く固定の設定は `config.ini`、
プログラムが次回へ持ち越す状態は `state.ini` と使い分ける（人が調整した設定を
プログラムが上書きする事故を防ぐため、両者は混ぜない）。
**設計上の理由**は[**設計書「4. 設定と実行モード」**](../ARCHITECTURE.md#4-設定と実行モード)を参照。

**基本の使い方**（`src/config.py` は不要。エディタ補完も効く）:

```python
from comken import config

# 初回アクセス時にカレントディレクトリの config.ini を1度だけ読む（遅延読み込み）
folder = config.REPORT.OUTPUT_FOLDER
path = config.FILES.INPUT_FOLDER / "支店A.csv"

# config.ini が別の場所にあるときは Config(path) を直接呼んで使う
from comken.core.config import Config

local_config = Config(r"C:\作業\config.ini")
```

```ini
; config.ini（プロジェクト固有の非機密設定）。命名・配置の規約は
; [**CONVENTIONS.md**](../CONVENTIONS.md#5-configini-の書き方) を参照。

[REPORT]
OUTPUT_FOLDER = ./output
TEMPLATE_PATH = \\nas-server\templates\template.xlsx
```

**列の対応は config.ini ではなく、利用側のコードの先頭に定数で書く**（どこで動かしても
同じ値で、変更の履歴を git に残すため）。対応表は**見出し名**で書き、列記号（`X` / `AB` …）で
依頼が来たら見出し名に直す。列記号で書くと、列が挿入されたときに黙ってずれて気付けない。

```python
TRANSFER_MAPPING = {"お名前": "氏名"}
```

**値の型変換ルール**（`true` / `false` は bool、`[a, b, c]` は list[str]、
`_FOLDER` / `_PATH` で終わるキーと絶対パス・相対パスは Path、整数は int、
小数は float、それ以外は str になる）:

- **`yes` / `no` / `on` / `off` は bool に変換しない**（str のまま）。
  `true` / `false` 以外の `yes` / `on` / `1` / `0` を bool にすると、
  `1` が「数値の1」なのか「ON の意味」なのか曖昧になる事故を避けるため。
  数値を文字列として使いたい場合はコード側で `str()` に変換する
- **`_FOLDER` / `_PATH` で終わるキーは、区切り文字が無くても `Path` になる。**
  `INPUT_FOLDER = input` と書けば `config.ini` と同じ階層の `input` フォルダを指す
  （`./` を付ける必要はない）。`config.FILES.INPUT_FOLDER / "data.csv"` のように
  `/` で連結しやすいのはそのせい
- 値が空なら `""`（str のまま）、`https://` などの URL を含む値も `str` のまま。
  キー名以外の値（`NAME = input` など）も `str` のまま
- **パスは引用符で囲んで書いても読み取れる。** 引用符の 1 組を外してから型変換する

**リスト値は `[...]` で囲んで書く**（カンマ区切り。改行区切りも可）。
`[...]` で囲むのは「1要素のリスト」と「ただの文字列」を区別するため
（カンマの有無だけで判定すると、リストを1件に減らした途端に文字列になり、
for ループが文字単位になる事故が起きる）。

```ini
[REPORT]
TARGET_SHEETS = [支店A, 支店B, 集計]
```

```python
config.REPORT.TARGET_SHEETS   # → ["支店A", "支店B", "集計"]
```

**エディタの補完候補（型スタブの自動生成）:**
config を初めて読むと、config.ini から補完用スタブ `typings/comken/` が自動生成される。
VS Code + Pylance がこれを読み、セクション・キーが型付きで補完される
（config.ini を変更すると次の実行で更新される）。生成された `typings/` は手で編集せず、
`.gitignore` に含める（自動生成物）。

なお**ブラウザの設定は config.ini には書かない**。`BrowserOptions` のインスタンス
（`src/browser_options.py`）で行う（Browser を参照）。

---

### State

`state.ini` はプログラムが次回へ持ち越す状態を置く場所。`state.ini` が無い初回実行は
空の状態で続行する。値は文字列・数値・bool・文字列リストの型を保って読み戻せる。
壊れたファイルは続きの位置を失わないよう、初回扱いにせずエラーで止まる
（dry-run 中の `set()` の扱いなど、詳細は設計書を参照）。

```python
from comken.core.state import State

state = State()                         # 実行フォルダ直下の state.ini
last_file = state.get("LAST_FILE")     # 無ければ None
position = state.get("POSITION", 0)    # 既定値も指定できる
state.set("LAST_FILE", "data.csv")    # その場で保存
```

---

### Logger

| 動かし方 | 呼ぶもの | 出力先 |
|---|---|---|
| 社内の RPA 基盤から動かす | `setup_logging(Backoffice)` など（環境クラスを渡す） | 環境クラスの `LOG_ROOT` の下 |
| 手元で単体で動かす | `comken_logger.setup_local_logging()` | コンソールと `logs/local-YYYY-MM-DD.log` |

どちらもアプリの入口（`main.py`）で 1 回だけ呼ぶ。`src/` 以下では `logging.getLogger(__name__)` を使うだけ。
社内環境では `setup_logging()` に環境クラスを渡し、root logger を設定する。
二重呼び出し時の挙動や `LOG_ROOT` / `LOG_FOLDER_NAMES` の二段構成は
[**HISTORY.md**](../HISTORY.md#9-ロギング)を参照。

```python
# main.py（アプリの入口で1回だけ呼ぶ）
from comken.core.logger import Backoffice, setup_logging

setup_logging(Backoffice)

# RPA 基盤を通さず単体実行するときは setup_local_logging() にする。
# None を返さないので、logger は getLogger(__name__) で取る
from comken import comken_logger

comken_logger.setup_local_logging()  # コンソールと logs/local-YYYY-MM-DD.log（UTF-8）へ出力
logger = logging.getLogger(__name__)
```

---

## 関連

- [README](../../README.md) — ライブラリ全体の概要と環境構築
- 公開 API — 型ヒント付き署名・引数・戻り値・例外（`python tools\export_for_chat.py` で生成）
