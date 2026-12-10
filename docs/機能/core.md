# core（部品）

[README（ドキュメントの入口）へ戻る](../../README.md)

名前を `__all__` で公開している **いちばん浅い** パッケージ・モジュールから取る部品の説明です
（[CONVENTIONS_PYTHON.md §3](../CONVENTIONS_PYTHON.md#3-import-の書き方)）。
`comken` 直下にあるものは `from comken import X`、それ以外は
`from comken.core.dates import today` / `from comken.core.text import normalize` /
`from comken.core.timer import Timer` のように書く。
**特定のアプリや外部サービスを触らない**ものだけがここに入る
（Excel・CSV・ブラウザなどは `comken.toolbox`、Windows のフォルダ取得は [Windows 操作](windows.md)）。

| やりたいこと | 使うもの | import 元 |
|---|---|---|
| ファイルを移動・コピーする | `move_file` / `copy_file` | `comken.core.files` |
| 日付入りのファイルを探す | `find_dated_file` | `comken.core.files` |
| ファイル名から日付を取る | `date_in_name` | `comken.core.dates` |
| 表を突合・集計・差分する | pandas の DataFrame（下の「表データ」） | `pandas` |
| キーを 10 桁 0 埋めでそろえる | `zero_pad` | `comken.core.text` |
| 秒数を待つ・条件を満たすまで待つ | `wait_seconds` / `wait_until` | `comken.core.wait` |
| ファイルが来るまで待つ・書き終わるまで待つ | `wait_for_file` / `wait_until_stable` | `comken.core.wait` |
| セルの値を日付にする | `parse_cell_date` | `comken.core.dates` |
| 表記揺れをそろえて比べる | `normalize` / `remove_spaces` | `comken.core.text` |
| 管理表の「○／有効」を判定する | `is_enabled_mark` | `comken.core.text` |
| 失敗したらやり直す | `retry` | `comken.core.retry` |
| 処理時間を測る | `Timer` / `measure` | `comken.core.timer` |
| zip にする・展開する | `zip_folder` / `zip_files` / `unzip` | `comken.core.files` |
| 設定を読む／次回へ状態を持ち越す | `config` / `State` | `comken` / `comken.core.state` |

## ファイルを探す・動かす

### ファイルの移動・コピー（move_file / copy_file）

shutil を知らなくても使えるラッパー。ルールは共通で
「**dst が既存フォルダならその中へ、それ以外はファイルパス扱い（親フォルダ自動作成）、同名は上書き**」。

```python
from comken.core.files import copy_file, move_file

move_file("report.xlsx", r"C:\作業\output")            # フォルダの中へ移動
move_file("report.xlsx", r"C:\作業\output\売上.xlsx")   # 名前を変えて移動（out フォルダがなければ作られる）
copy_file("report.xlsx", r"C:\作業\backup")             # コピー（元ファイルは残る。更新日時も保持）
# 返り値は移動・コピー後の Path
```

### ファイル名の組み立て・検索

```python
from comken.core.dates import date_in_name, today
from comken.core.files import find_dated_file

FOLDER = r"\\nas-server\share"

# 今日の日付付きファイル名を組み立てる。f-string と ``Path.with_stem()`` のどちらか。
# 拡張子は **名前の文字列に含めて** 書く（引数 ext / extension は廃止）
f"売上レポート_{today():%Y%m%d}.xlsx"           # → "売上レポート_20260711.xlsx"
f"{today():%Y%m_%}月次レポート.xlsx"             # → "202607_月次レポート.xlsx"
# 拡張子なしの名前は FileSuffixMissingError で止める（黙って ".xlsx" は付けない）

# ファイル名に含まれる最初の日付を取得（なければ None）
file_date = date_in_name("売上_20260729.csv")            # → datetime.date(2026, 7, 29)

# 名前を含み、ファイル名の日付が対象日（省略時=今日）のファイルを 1 件返す。
# 探す名前には拡張子を含める。判定は「同じ拡張子（大文字小文字は区別しない）で、`name` の拡張子を
# 除いた本体部分がファイル名の本体部分に **含まれている**（部分一致）」。日付の位置・書式は問わない
path = find_dated_file(FOLDER, "売上レポート.xlsx")               # → 売上レポート_20260711.xlsx など
path = find_dated_file(FOLDER, "売上レポート.csv")                # → 売上レポート_20260711.csv など

# 別日のファイルを探したいときは for_date を渡す
import datetime
path = find_dated_file(FOLDER, "売上レポート.xlsx", for_date=datetime.date(2026, 7, 29))

# 見つからないときは ComkenFileNotFoundError（FileNotFoundError でもある）。
# メッセージにフォルダ・名前・探した日付と対処が出る。
```

> 部分一致なので、`売上.csv` を探すと `売上明細_20260711.csv` も対象になる。
> 紛らわしい名前が同じフォルダにある場合は、探したい名前を長くする
> （`売上明細.csv` を探すなど）。

### 待機（wait）

`time.sleep` の代わりに単位を明示して書ける。「条件が満たされるまで待つ」もループを書かずに済む。

```python
from comken.core.wait import wait_until
from comken.core.wait import wait_seconds

wait_seconds(3)     # 3秒待つ
wait_seconds(0.5)   # 0.5秒待つ

# 条件が True になるまで待つ（デフォルト: 最大60秒・1秒間隔）
ok = wait_until(lambda: Path(r"C:\作業\result.xlsx").exists())
if not ok:
    raise TimeoutError("ファイルが生成されませんでした")

# タイムアウト・間隔を変える場合
ok = wait_until(lambda: 条件, timeout=120, interval=2)
```

### セル値→日付（parse_cell_date）

Excel の日付列は型がバラバラで来る（`datetime.datetime` / `datetime.date` / 文字列）のを
`datetime.date` に揃えて返す関数。

```python
from comken.core.dates import parse_cell_date

parse_cell_date(datetime.datetime(2026, 4, 22, 12, 30))  # → date(2026, 4, 22)
parse_cell_date("2026/04/22")                             # → date(2026, 4, 22)
parse_cell_date("2026年04月22日")                          # → date(2026, 4, 22)
parse_cell_date("2026/04/22 00:00:00")                    # → date(2026, 4, 22)
parse_cell_date("日付ではない")                            # → None
parse_cell_date(None)                                     # → None
```

新しい書式を足すときは `comken/core/dates/parse.py` の `_DATE_TEXT_FORMATS` に
タプル要素を追加する。

`month_start` / `month_end` / 年度 (`fiscal_year`) の使い方は
[dates.md](dates.md) を参照。日付書式の変換は `strftime` / `strptime` を
そのまま使う（[dates.md「書式の変換」](dates.md#書式の変換)）。

### テキスト正規化（normalize / remove_spaces)

業務データによくある表記揺れ（全角英数・半角カナ・全角スペース）を揃える。
`"1001"` と `1001.0`、`Ａ１` と `A1`、前後の空白の違いを同じ文字列にそろえる。
突合する前にキーをこの関数でそろえると「見た目は同じなのに一致しない」問題を防げる。
`None` と DataFrame の空のセル（NaN・`pd.NA`・NaT）は `""` になる。

元に戻せない変換（NFKC）なので、**書き戻すデータには使わず、比べるときの鍵にだけ使う**。
Python の中の文字は NFKC にそろえる方針で、Excel の `ASC` / `JIS` 関数とは別の変換
（NFKC は英数字を半角、カナを全角にする。`ASC` は両方半角、`JIS` は両方全角）。

```python
from comken.core.text import normalize, remove_spaces

normalize("ＡＢＣ１２３")          # → "ABC123"（全角英数 → 半角）
normalize("ｱｲｳ")                  # → "アイウ"（半角カナ → 全角）
normalize("（株）")                # → "(株)"（全角記号 → 半角）
normalize(1000.0)                  # → "1000"（整数値の小数は整数に。Excel の数値 ↔ CSV の文字列）

# 前後のスペース除去は組み込みの str.strip() を使う（全角スペース U+3000 も取れる）
"　山田　太郎　".strip()           # → "山田　太郎"
remove_spaces("０３－１２３４　５６７８")  # → "０３－１２３４５６７８"（全部除去）

# 突合前に、キー列を正規化した列を作って merge する例
left["キー"] = left["顧客ID"].map(normalize)
right["キー"] = right["顧客ID"].map(normalize)
merged = left.merge(right, on="キー", how="left")
```

### 引用符の除去（`strip_wrapping_quotes`）

Windows の「パスのコピー」は `"C:\作業\data.csv"` のように引用符付きで
貼り付けられる。`strip_wrapping_quotes` は、その引用符の 1 組だけ外す
（引用符が対になっていない値はそのまま返す）。

`CSV` / `Excel` / `FileBase` は、パスを文字列で渡したときは引用符を外してから
`Path` にする。`Path` で渡したものは触らない。

```python
from comken.core.text import strip_wrapping_quotes

strip_wrapping_quotes('"C:\\作業\\data.csv"')  # → "C:\\作業\\data.csv"
```

### 管理表セルの真偽判定（`is_enabled_mark`）

Excel / CSV の管理表（レポート管理表・スケジュール管理表など）の
「有効」列の値を 1 か所で判定する。 `soql-collector` やダウンローダーが
それぞれで重複していた ``"○"`` / ``"有効"`` / ``"yes"`` 判定を 1 箇所に
まとめるためのもの。

```python
from comken.core.text import is_enabled_mark

is_enabled_mark("有効")      # → True
is_enabled_mark("○")         # → True
is_enabled_mark("YES")       # → True
is_enabled_mark("1")         # → True（Excel セルでは文字列として来る）
is_enabled_mark(1)           # → True（int で来た場合）
is_enabled_mark(True)        # → True（bool そのまま）
is_enabled_mark("無効")      # → False
is_enabled_mark("×")         # → False
is_enabled_mark("no")        # → False
is_enabled_mark("0")         # → False
is_enabled_mark(None)        # → False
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

t = Timer("転記処理")
with t:
    ...
print(t.elapsed)              # 経過秒数を値として使える

# ログ文言を変えたいときは message を渡す（{name} / {elapsed} が使える）
with Timer("CSV読み込み", message="{elapsed} [{name}]"):
    ...
# ログ: 3.21秒 [CSV読み込み]

# 経過時間の書式を変えたいときは time_format を渡す
# ``datetime.strftime`` と全く同じ書き方。``%H`` / ``%M`` / ``%S`` などの
# 書式がそのまま使える（``%I`` / ``%p`` / ``%%`` なども可）。
# 経過秒は整数秒に四捨五入（0.5 は切り上げ）してから整形する。
with Timer("CSV読み込み", time_format="%H:%M:%S"):
    ...
# ログ: CSV読み込み: 00:00:03

# 既定（time_format=None）は小数2桁＋「秒」の形
with Timer("CSV読み込み"):
    ...
# ログ: CSV読み込み: 3.21秒
```

### デバッグ用 measure（`comken.debug()` 中だけログ）

| | `Timer` | `measure` |
|---|---|---|
| ログが出るとき | **いつも** | `with comken.debug():` の中だけ |
| ログのレベル | INFO | DEBUG |
| 書き方 | `with Timer("名前"):` / `@Timer("名前")` | `@measure` |
| 使う場面 | どこが遅いかを普段から記録する | 止まったときに、どこで止まったかを後から調べる |

`Timer` は**常に**ログが出る。`measure` は `with comken.debug():` ブロック内でのみ
DEBUG ログが出る。普段は無音で、止まったときだけ `with comken.debug():` を
`main.py` で `main()` を囲む形に直して再実行すれば、どの処理で止まったかが
後から分かる。

```python
from comken.core.timer import measure

@measure
def build_report():
    ...
```

ログは関数ごとに次の2行（例外時は別の1行）になる:

```
DEBUG Excel.save: 開始
DEBUG Excel.save: 完了 1.234秒
```

「どのファイルで止まったか」を知りたいときは呼び出し側がログへ出す。

### ファイル出現待ち（wait_for_file）

業務自動化で頻出する「共有サーバーから CSV が落ちてくるのを待つ」「RPA 基盤が
ファイルを置くのを待つ」を 1 関数で済ませる。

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
書き込み途中でも `is_file()` が True になる）。他システムが共有サーバーへ置きにくる
ファイルを読むときは、書き込み完了まで待つ。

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

```mermaid
flowchart LR
    other["他のシステムが<br/>共有サーバーへ置く"] -.-> wf
    wf["wait_for_file<br/>名前に合うファイルが<br/>現れるまで待つ"] --> ws["wait_until_stable<br/>サイズと更新時刻が<br/>stable_for 秒変わらなくなるまで待つ"] --> read["読む"]
```

`find_dated_file()` は1 回探すだけなので「無ければ待つ」は `wait_for_file()` を使う。

### zip 圧縮・展開（zip_folder / zip_files / unzip）

Windows のエクスプローラーで作られた zip（日本語ファイル名）も文字化けせず展開できる。

```python
from comken.core.files import unzip, zip_files, zip_folder

zip_folder(r"C:\作業\reports")                       # → C:\作業\reports.zip
zip_files(["a.xlsx", "b.csv"], r"C:\作業\提出用.zip")
unzip(r"C:\作業\data.zip")                           # → C:\作業\data\ に展開
```

---

## 表データ（pandas の DataFrame）

comken の CSV・Excel・Access・Salesforce は、表を pandas の `DataFrame` で返し、`DataFrame` を受け取る。
絞り込み・突合・集計・差分は pandas の書き方そのままで書く。comken 独自の表クラスは持たない
（引き継いだ人が pandas の資料をそのまま使えるようにするため）。

| やりたいこと | pandas での書き方 |
|---|---|
| 条件で絞り込む | `df[df["担当者"] == "山田"]` |
| 1 キー 1 行の表から値を引く（XLOOKUP） | `left.merge(master, on="注文番号", how="left", validate="many_to_one")` |
| キーごとに合計する（SUMIF） | `df.groupby("注文番号", as_index=False)["金額"].sum()` |
| 2 つの表の追加・削除・変更を出す | `before.merge(after, on="社員番号", how="outer", indicator=True)` |
| 列名を付け替える | `df.rename(columns={"取引先": "顧客名"})` |
| 列の値をまとめて変える | `df["顧客ID"] = df["顧客ID"].map(lambda v: zero_pad(v, 10))` |

動く例は `examples/advanced/excel_key_transfer`（merge・groupby）と
`examples/advanced/csv_diff_report`（`indicator=True` での差分）にある。

### 型は pandas が推測する。先頭のゼロが要る列は `dtype` で文字列にする

CSV・Excel を読むと、数字だけの列は数値になる（`"0001"` は `1` になる）。社員番号・顧客ID のように
先頭のゼロに意味がある列は、読むときに `dtype={"社員番号": str}` を渡す。

空のセルは欠損値（`NaN`）になる。CSV・Excel に書くときは、欠損値（`NaN`・`None`・`NaT`・`pd.NA`）は
空のセルとして書く。

### merge のキーは型をそろえる

pandas の `merge` は、キー列の型が合わないときに次のように振る舞う。

- 文字列の列と整数の列をキーにすると `ValueError` で止まる。止まったら、両方を `dtype=str` で読むか
  `astype(str)` でそろえる
- 空欄があって小数になった列（`1001.0`）と整数の列（`1001`）は、正しく一致する
- **1 つの列に文字列と数値が混ざっている（object 型の）列は、エラーにならずに一致しない。**
  Excel で一部のセルだけ文字列で入っている列で起きる。キーを `normalize` か `zero_pad` で
  そろえた列を作ってから merge すると防げる

キーの重複で行が増えるのを防ぐには、`merge(..., validate="many_to_one")` のように `validate` を付ける。
重複していると `MergeError` で止まる。

---

## 設定・状態・ログ・実行モード

### 実行モード（バージョン / デバッグ / dry-run）

実行モードの切り替えは **`with dry_run():` / `with debug():` の context manager**。
**設計上の理由**（`config.ini` を読まない理由・旧 `[RUN]` セクションの廃止経緯など）は
[**設計書「4. 設定と実行モード」**](../ARCHITECTURE.md#4-設定と実行モード)と [**HISTORY.md**](../HISTORY.md#1-設定と非機密情報の扱い)を参照。

```python
import comken

comken.__version__        # → "1.3.0"

# デバッグモード: `with debug():` ブロック内でのみ @measure が DEBUG ログを出す。
with comken.debug():
    run()

# dry-run モード: 外部に影響する操作を実行せず、内容だけ [DRY-RUN] 付きで INFO ログに出す。
# 読み取り（CSV・Excel の読み込み）は通常どおり実行される
with comken.dry_run():
    run()
```

自作関数の出入りを同じ仕組みで記録できる（デバッグモード中だけログが出る）:

```python
from comken.core.timer import measure

@measure
def build_report():
    ...
```

`@measure` は**関数名（qualname）だけ**をログに出す。引数・戻り値は出さない
（DPAPI のトークン・client_secret・パスワードを扱うため、汎用デコレータが
自動で引数を出す形になっていると、いつか秘密の値がログへ載る危険があるため）。
「どのファイルで止まったか」を知りたいときは、呼び出し側が処理対象をログに出す。

雛形プロジェクトでは `with comken.debug():` を `main()` を囲む形で
`main.py` に書き、止めたい処理単位で on/off する（`config.ini` の旧 `[RUN]` セクションは
廃止済みのため、書いても効きません。詳細は[**HISTORY.md**](../HISTORY.md#1-設定と非機密情報の扱い)）。

---

### Config

`config.ini` を `config.SECTION.KEY` の形式で読み込む。

| | `config.ini` | `state.ini` |
|---|---|---|
| 書く人 | 人（業務担当者） | プログラム |
| 中身 | フォルダの場所・対象年月など、人が変える設定 | 前回どこまで処理したかなど、次回へ持ち越す状態 |
| 読み書き | `config.SECTION.KEY`（読むだけ） | `State().get()` / `State().set()` |
| 無いとき | example から作って止まる | 空の状態で続ける |

**基本の使い方**（`src/config.py` は不要。エディタ補完も効く）:

```python
from comken import config

# 初回アクセス時にカレントディレクトリの config.ini を1度だけ読む（遅延読み込み）
folder = config.REPORT.OUTPUT_FOLDER
path = config.FILES.INPUT_FOLDER / "支店A.csv"

# config.ini が別の場所にあるときは Config(path) を直接呼んで使う
from comken.core.config import Config

local_config = Config(r"C:\作業\config.ini")
folder = local_config.REPORT.OUTPUT_FOLDER
```

> **補完（Pylance）:** config を初めて読むと、config.ini から補完用スタブ
> `typings/comken/core/`（config.pyi）と `typings/comken/__init__.pyi` が自動生成される。
> VS Code + Pylance で `config.SECTION.KEY` が型付き補完される（typings/ は .gitignore 推奨）。
> `Config()` を一度呼ぶだけで、スタブは自動更新される。

明示的にインスタンスを持ちたい場合（テストや複数 ini の読み分けに）:

```python
from comken import Config

config = Config()                      # カレントディレクトリの config.ini
config = Config("path/to/config.ini")  # パスを指定する場合
```

```ini
; config.ini（プロジェクト固有の非機密設定を書く）。
; 命名・配置の規約（セクション名・キー名は大文字、パスは config.ini からの相対パスが既定）は
; [**CONVENTIONS.md**](../CONVENTIONS.md#5-configini-の書き方) を参照。

[REPORT]
OUTPUT_FOLDER = ./output
TEMPLATE_PATH = \\nas-server\templates\template.xlsx
```

```python
config.REPORT.OUTPUT_FOLDER # → Path
config.REPORT.TEMPLATE_PATH # → Path
```

**列の対応は config.ini ではなく、利用側のコードの先頭に定数で書く**（どこで動かしても同じ値で、
変更の履歴を git に残すため）。対応表は**見出し名**で書き、列記号（`X` / `AB` …）で依頼が
来たら見出し名に直す。列記号で書くと、列が挿入されたときに黙ってずれて気付けないため。

```python
TRANSFER_MAPPING = {"お名前": "氏名"}
```

**値の型変換ルール:**

| config.ini の値 | 返る型 |
|---|---|
| `true` / `false`（大文字小文字問わず） | bool に自動変換 |
| `yes` / `no` / `on` / `off` | **変換しない**（str のまま） |
| `[a, b, c]` | list[str] に自動変換 |
| キー名の末尾が `_FOLDER` / `_PATH` の値（空と URL を除く） | Path に自動変換 |
| 整数（`10` など） | int に自動変換 |
| 小数（`1.5` など） | float に自動変換 |
| 絶対パス（`C:\...` / `\\...` / `/...`） | Path に自動変換 |
| その他の文字列 | str のまま |

`true` / `false` 以外の `yes` / `on` / `1` / `0` を bool に変換しないのは、
`1` が「数値の1」なのか「ON の意味」なのか曖昧になる事故を避けるため。
数値を文字列として使いたい場合（シート名 `"2024"` など）はコード側で `str()` に変換する。

**キー名の末尾が `_FOLDER` / `_PATH` の値は、区切り文字が無くても `Path` になる。**
`INPUT_FOLDER = input` と書けば `config.ini` と同じ階層の `input` フォルダを指す
（`./` を付ける必要はない）。`config.FILES.INPUT_FOLDER / "data.csv"` のように
`/` で連結しやすいのはそのせい。ただし、

- 値が空なら `""`（str のまま）
- `https://` などの URL を含む値は `str` のまま

となる。キー名以外の値（`NAME = input` など）は今までどおり `str` のまま。

**パスは引用符で囲んで書いても読み取れます。** Windows の「パスのコピー」は
`"C:\作業\data.csv"` のように引用符付きで貼り付けられるため、引用符の 1 組は
外してから型変換する（上の表どおり `Path` になる）。

**リスト値は `[...]` で囲んで書く**（カンマ区切り。改行区切りも可）:

```ini
[REPORT]
TARGET_SHEETS = [支店A, 支店B, 集計]
ONE_SHEET = [支店A]
```

```python
config.REPORT.TARGET_SHEETS   # → ["支店A", "支店B", "集計"]
config.REPORT.ONE_SHEET       # → ["支店A"]（1要素でもリスト）
```

`[...]` で囲むのは「1要素のリスト」と「ただの文字列」を区別するため
（カンマの有無だけで判定すると、リストを1件に減らした途端に文字列になり、
for ループが文字単位になる事故が起きる）。

**エディタの補完候補（型スタブの自動生成）:**

属性は実行時に動的に作られるため、そのままではエディタが `config.REPORT.` の先を補完できない。
そのため config を初めて読むと、config.ini から補完用スタブ `typings/comken/`
（config.pyi + `__init__.pyi`）が自動生成される。VS Code + Pylance がこれを読み、
セクション・キーが型付きで補完される（config.ini を変更すると次の実行で更新される）。

まだ一度も実行していない状態で先にスタブだけ作りたい場合は `from comken import config`
を1度実行すれば自動生成される（`Config()` 初期化時に `typings/comken/` が更新される）。

生成された `typings/` は手で編集せず、`.gitignore` に含める（自動生成物）。

なお**ブラウザの設定は config.ini には書かない**。`BrowserOptions` のインスタンス
（`src/browser_options.py`）で行う（Browser を参照）。

---

### State

人が書く固定の設定は `config.ini`、プログラムが次回へ持ち越す状態は `state.ini` と
使い分ける。人が調整した設定をプログラムが上書きする事故を防ぐため、両者は混ぜない。

```python
from comken.core.state import State

state = State()                         # 実行フォルダ直下の state.ini
last_file = state.get("LAST_FILE")     # 無ければ None
position = state.get("POSITION", 0)    # 既定値も指定できる
state.set("LAST_FILE", "data.csv")    # その場で保存
```

`state.ini` が無い初回実行は空の状態で続行する。値は文字列・数値・bool・文字列リストの
型を保って読み戻せる。壊れたファイルは続きの位置を失わないよう、初回扱いにせずエラーで止まる
（dry-run 中の `set()` の扱いなど、詳細は[**設計書「4. 設定と実行モード」**](../ARCHITECTURE.md#4-設定と実行モード)）。

実際に保存される内容:

```ini
[STATE]
LAST_FILE = "data.csv"
POSITION = 42
```

---

### Logger

| 動かし方 | 呼ぶもの | 出力先 |
|---|---|---|
| 社内の RPA 基盤から動かす | `setup_logging(Backoffice)` など（環境クラスを渡す） | 環境クラスの `LOG_ROOT` の下 |
| 手元で単体で動かす | `comken_logger.setup_local_logging()` | コンソールと `logs/local-YYYY-MM-DD.log` |

どちらもアプリの入口（`main.py`）で 1 回だけ呼ぶ。`src/` 以下では `logging.getLogger(__name__)` を使うだけ。

社内環境では `setup_logging()` に環境クラスを渡し、root logger を設定する。
二重呼び出し時の挙動や `LOG_ROOT` / `LOG_FOLDER_NAMES` の二段構成など、詳細は
[**HISTORY.md**](../HISTORY.md#9-ロギング)を参照。

```python
from comken.core.logger import Backoffice, setup_logging

setup_logging(Backoffice)
```

RPA 基盤を通さず単体実行するときは、`setup_local_logging()` で root logger を設定する。
`setup_local_logging()` は `None` を返さないので、logger は `getLogger(__name__)` で取る。

```python
# main.py
from comken import comken_logger

comken_logger.setup_local_logging()  # コンソールと logs/local-YYYY-MM-DD.log（UTF-8）へ出力
logger = logging.getLogger(__name__)
logger.info("処理開始")
```

```python
# src/ 以下のモジュール
import logging

logger = logging.getLogger(__name__)
logger.info("CSV読み込み完了: %d件", len(rows))
```

---

## 関連

- [README](../../README.md) — ライブラリ全体の概要と環境構築
- 公開 API — 型ヒント付き署名・引数・戻り値・例外（`python tools\export_for_chat.py` で生成）
