# comken コーディング規約

**comken 固有の**規約。言語に関係ないルールは [共通規約](CONVENTIONS_COMMON.md)、Python は
[Python 規約](CONVENTIONS_PYTHON.md)、VBA は [VBA 規約](CONVENTIONS_VBA.md) にあり、ここでは繰り返さない。

| 読む人 | 読むもの |
|---|---|
| comken を使うプロジェクトを書く人 | 共通 → Python 1〜14 章・20 章 → この文書の 1〜7 章 |
| comken 本体を編集する人 | 上に加えて、Python 15〜19 章 → この文書の 8 章以降 |
| VBA を書く人 | 共通 → VBA |

## 目次

1. [import してよい名前](#1-import-してよい名前)
2. [例外](#2-例外)
3. [ロギング](#3-ロギング)
4. [日時](#4-日時)
5. [config.ini の書き方](#5-configini-の書き方)
6. [選択肢を渡す引数](#6-選択肢を渡す引数)
7. [リソース管理（with 文）](#7-リソース管理with-文)
8. [外部依存ライブラリの実装規則（Excel / Windows / ブラウザ）](#8-外部依存ライブラリの実装規則excel-windows-ブラウザ)
9. [公開メソッドの動詞](#9-公開メソッドの動詞)
10. [サイト／組織クラスを昇格させる基準](#10-サイト組織クラスを昇格させる基準)
11. [例外クラスを足す基準](#11-例外クラスを足す基準)
12. [品質確認](#12-品質確認)
13. [コードを読む順番](#13-コードを読む順番)

---

## 1. import してよい名前

[README「使うときの約束」](../README.md#使うときの約束)に従う。書き方（相対 import 禁止など）は
[Python 3 章](CONVENTIONS_PYTHON.md#3-import-の書き方)。

## 2. 例外

**プロジェクトで独自の例外クラスを作らない。** comken の例外（`ComkenError` 系）か Python の標準例外
（`ValueError` など）を使う。プロジェクトごとに例外を作ると、覚える型がその数だけ増えるため。

例外として、他の処理の土台になる基幹プロジェクト（`Salesforceレポートダウンローダー` など）は持ってよい。
その場合も comken の例外を継承し、呼び出し側が型で処理を変えるものだけにする（11 章と同じ基準）。

## 3. ロギング

書き方とレベルの選び方は [Python 8 章](CONVENTIONS_PYTHON.md#8-ロギング)、実行時のログ設定は
[core「Logger」](機能/core.md#logger)。

**comken の操作の前後に、同じ内容のログを足さない。** `click()` や `read_text()` などは自動でログを残す
（量が多いので DEBUG。既定の出力は INFO 以上）。自分で足すのは、comken のログでは分からない
**分岐の理由**だけで、後から読めるように `logger.info` で出す。

```python
# 良い（サイト固有の分岐の理由）
if ChangePasswordPage.PATH in current_url:
    logger.info("パスワード変更画面へ遷移しました: current_url=%s", current_url)
    self.to(ChangePasswordPage)

# 悪い（comken が出しているログの重複）
logger.debug("ログインボタンをクリックします")
self.click(self.LOGIN_BTN)
```

ページオブジェクトに `has_element()` + `click()` / `raise` を書く前に、`click_if_present()` や
`raise_if_shown()` など `Page` のメソッドで済まないか確かめる
（例は [browser.md「ログイン失敗まわり」](機能/browser.md#ログイン失敗まわり期限切れ認証エラー非同期の揺れ)）。

## 4. 日時

現在時刻・今日の日付は `comken` の `now()` / `today()` を使い、`datetime.now()` / `date.today()` を直接呼ばない。
業務日付・経過時間の扱いは [Python 10 章](CONVENTIONS_PYTHON.md#10-日時の扱い)。

## 5. config.ini の書き方

### どの値をどこに書くか

| 値 | 置き場所 |
|---|---|
| ファイル・フォルダの場所、接続先（サンドボックスか本番か）、業務側が文面を変えたい値（件名の言葉など） | `config.ini` |
| めったに変えない名前や値（API 名・列名・マスタ名・件数の上限・閾値）、列の対応表 | **使うファイルの先頭の定数** |

- **dry-run は config.ini に置かず、起動の引数で選ぶ。** 何も付けなければ dry-run、`python main.py --execute` のときだけ本当に書き込む。
  `main.py` で引数を見て `with dry_run(...)` に渡す。知らない引数は、動かさずに止める（理由は [HISTORY 1 章](HISTORY.md#1-設定の置き場所)）
- **`constants.py` に定数を集めない。** よく直す値は config.ini に出ているので、残りは使う場所の近くにあるほうが読みやすい。
  どこを直すかは、README の「直すところ」の表から引けるようにする
- **`settings.py` のような自前の設定読み込みを作らない。** `from comken import config` で `config.SECTION.KEY` を直接読む。
  読み直し・dataclass への詰め替え・既定値の補完・値の検証はどれもしない。
  型の変換は comken がする。既定値を補うと、config.ini に書いていない値で動いていることに気付けない
- **`Config` を継承しない。** `Config` はパスごとに同じインスタンスを返すので、サブクラスのメソッドは使えない

### セクション

決まった名前から選ぶ。`[FILES]` 以外は使うときだけ書く。

| セクション | 中身 |
|---|---|
| `[FILES]` | 入力元・出力先のパス（フォルダもファイルも） |
| `[CSV]` / `[EXCEL]` | 読み書きの設定（文字コード・シート名・見出し行など） |
| `[ACCESS]` | Access の場所と、読むクエリの名前 |
| `[SALESFORCE]` | 接続の切り替え（`SANDBOX` など） |
| `[BROWSER]` | ブラウザの設定（`HEADLESS` など） |
| `[CREDENTIALS]` | 認証情報のシステム名（値そのものは DPAPI） |

業務の言葉（件名など）のようにどれにも入らないものだけ、中身が分かる名前のセクションを足す。

### 値

```ini
[FILES]
; フォルダは 1 個だけ。ファイル名は 1 行 1 ファイルに分ける（毎日・毎月ここだけ書き換える）
INPUT_FOLDER = ./input
INPUT_受注_EXCEL = 受注一覧.xlsx
OUTPUT_FOLDER = ./output
```

- パスは config.ini からの相対パスで書く。キー名が `_FOLDER` / `_PATH` で終わる値は `Path` になる
- **キー名に関係なく、`/` や `\` を含む値も `Path` になる**（URL を除く）。件名や本文に使う言葉には `/` と `\` を入れない

## 6. 選択肢を渡す引数

Excel COM の保存形式など決まった選択肢は、生の文字列ではなく comken の定数クラスで渡す
（[Python 12 章](CONVENTIONS_PYTHON.md#12-dataclass定数クラスの使い分け)）。

```python skip
save_as(path, file_format=FileFormat.CSV)
```

## 7. リソース管理（with 文）

`Excel` / `CSV` / `BrowserSession` などは `with` 文で開く。`with` が使えない COM オブジェクトの解放は
[Python 11 章](CONVENTIONS_PYTHON.md#11-リソース管理with-文)。

```python
with Excel("data.xlsx") as f:
    table = f.read("Sheet1")
```

---

## 8. 外部依存ライブラリの実装規則（Excel / Windows / ブラウザ）

- **依存ライブラリや標準ライブラリにある関数を作り直さない・包み直さない**（列記号の変換は openpyxl の
  `get_column_letter` を直接使う、など）
- **Windows でしか動かさない。** 他の OS 向けの分岐・テストの skip・CI を足さない

### Excel（openpyxl）

Excel の読み書きは `Excel` を使い、openpyxl を直接触るのは comken に機能が無いときだけ。
シートへの書き込み・書式・テーブル操作は `f.sheet(name)` で取る `Sheet` に、`Excel` にはブック単位の操作だけを置く。
書式の設定は、処理とは別の関数に分ける。

| 禁止 | 理由 |
|---|---|
| `data_only=False` のまま数式セルを上書き | 数式が消える |
| 巨大ファイルをそのまま `load_workbook` | メモリ不足。`read_only=True` を使う |

### Windows 操作（pywin32）

pywin32 は VBA マクロの実行（COM）・ウィンドウ操作（win32gui）・レジストリ（win32api）など、Windows 固有の API に限る。
ファイルのコピー・移動・削除は標準の `shutil` / `pathlib` を使う。

```python
import pywintypes

try:
    pass  # win32 処理
except pywintypes.error as e:
    logger.error("Win32 API エラー: code=%d, msg=%s", e.winerror, e.strerror)
    raise
```

### ブラウザ自動化（Selenium）

**失敗したときの画面は、自分で撮らない。** `BrowserSession` の `with` の中で例外が起きると、
`logs/error_セッション名_YYYYMMDD_HHMMSS.png` に自動で残る（[browser.md](機能/browser.md)）。

`save_screenshot()` を呼ぶのは、例外にならない見た目のズレや途中経過を残したいときだけ。
保存先は組み立てず、`logs/` からの相対で指定する。

```python
# 良い
session.save_screenshot(f"{name}.png", directory="errors")

# 悪い（logs/ の場所を決め打ちしている）
session.save_screenshot(Path("logs") / "errors" / f"{name}.png")
```

---

## 9. 公開メソッドの動詞

### 同じ操作には同じ動詞

名詞だけのメソッドや、`js()` のように処理が分からない略称は公開 API に使わない。

| 操作 | 動詞 | 例 |
|---|---|---|
| 処理・マクロ・クエリを実行する | `run_` | `run_macro()`, `run_query()` |
| データや値を読み取る | `read_` | `read_row_values()`, `read_text()` |
| 1件を検索する | `find_` | `find_element()` |
| 複数件を絞り込む | `filter_` | `filter_rows()` |
| 存在・状態を判定する | `is_` / `has_` / `can_` | `is_empty()`, `has_element()` |
| 件数を数える | `count_` | `count_elements()` |
| 差分を求める | `diff_` | `Table.diff()`, `Table.changes()` |
| 書き込む・保存する | `write_` / `save_` | `write_rows()`, `save_draft()` |
| 末尾へ追加する | `append_` | `append_rows()` |
| 生のスクリプトを実行する | `execute_` | `execute_script()` |

### 読み取り系メソッドの動詞

**戻り値の型と名前を一致させる。**

| 動作 | 名前 |
|---|---|
| 表として読む | `read() -> Table` |
| 大量データを逐次読む | `iter_rows()` |
| Table を list 化 | `to_rows()` |
| 単一レコード取得 | `get() -> dict` |
| SOQL | `query()` |
| Excel・CSV・Windows のセル/属性を読む | `read_*()` |

### 動詞表の例外

「一般的によく使われるから」だけを理由にした例外は認めない。認めているのは次だけ。

| 名前 | 理由 |
|---|---|
| HTTP の `get()`、キー・値ストアの `get()` / `set()` | 上の表のどの動詞とも意味が合わない |
| ページオブジェクトの `get_*`（`get_heading()` など） | Selenium / Playwright が `get_text()` の形で、`read_*` にすると書く人の直感と衝突する |
| `sf.report.get()` | 複数行を返すが、呼び出しの形としてこの方が自然 |
| `sf.report.describe()` | Salesforce の API 自身が定義の取得を describe と呼び、公式の文書やエラー文と対応が取れる |

---

## 10. サイト／組織クラスを昇格させる基準

`SiteBase`（ブラウザ）と `SalesforceBase`（組織）を継承したクラスには、`OWNER = "プロジェクト名 / 担当者"` を
必ず書く（起動時に検査する）。ライブラリに入れたものは `OWNER = "comken"` にする。

### どこに置くか

| 足すもの | 最終的な置き場所 | 見分け方 |
|---|---|---|
| **システムへの入り方**（URL・ログイン・画面操作） | `toolbox/browser/sites/`・`toolbox/salesforce/sites/` | 「〜を操作する」で説明できる |
| **システムを使った社内の手順**（管理表・保存先の規約・履歴・スケジュール） | 独立リポジトリ | 社内の決まりを知らないと説明できず、かつ複数のプロジェクトで使う |

例: 「勤怠サイトを開いて打刻画面へ行く」は `sites/`、「毎月末に管理表の全員分を締めて決まった名前で出す」は独立リポジトリ。
サイトクラスだけを独立リポジトリに置かない。

**どちらも、最初は必ずプロジェクト側（`src/sites/` など）に置く。** 後からライブラリへ移すのは簡単だが、
最初にライブラリへ入れると外せなくなる。

### ライブラリへ昇格する判断基準

次のどれかに当てはまったら、ライブラリ管理者に相談する。**移すかどうかは管理者が決める**
（プロジェクト側が勝手に `comken` 配下へファイルを置かない）。

- 2 つ目のプロジェクトが同じシステムを触り始めた
- 全社共通のシステムで、複数のプロジェクトから触るのが確実
- 認証情報の登録名（`kintai_client_id` など）を統一したい

画面が頻繁に変わる・試験的・そのプロジェクト固有の手順を含むものは、プロジェクト側に置いたままでよい。

独立リポジトリに切り出したものは comken を import するプロジェクトとして置き、comken 側からは import しない。
`pip install` で配るパッケージにもしない（HISTORY 6 章「レポート取得の分担」）。
代表例は `Salesforceレポートダウンローダー`。comken 側には履歴の形式と、管理番号で取得済みレポートを引く関数だけを残した。

### 昇格の手順

1. `src/sites/<システム>.py` を `comken/toolbox/browser/sites/`（Salesforce は `comken/toolbox/salesforce/sites/`）へ移す
2. `OWNER` を `"comken"` に変える
3. `NAME`（Salesforce は `DOMAIN_URL`）が空でないことを確かめる。空のクラスと、`_` で始まるファイル・フォルダは
   自動の登録（`core/discovery.py`）から外れる。`SITES` へ手で登録する必要はない
4. 利用側の import を `from comken.toolbox.browser.sites import <クラス名>` へ書き換える

ライブラリにあるものと同じ `NAME` のクラスをプロジェクト側で作ると、起動時に `BrowserError` で止まる。

### 管理者が扱うのは、連絡が来たものだけ

連絡なしの継承を探す仕組み（走査ツール・利用履歴・事前登録）は作らない。止められないものを探す道具は、
その道具を保守する仕事だけが残る。連絡の無いクラスは、そのプロジェクトの持ち物として扱う。
`OWNER` は監視のためではなく、継承する人に「誰の持ち物か」を一度考えてもらうためと、必要なときに grep できるようにするため。

---

## 11. 例外クラスを足す基準

例外体系の全体は [ARCHITECTURE「5. 例外体系」](ARCHITECTURE.md#5-例外体系)。

**個別の例外クラスを作るのは、呼び出し側が型で処理を変える必要がある場合だけ**
（`except SheetNotFoundError:` で「シートが無ければ空として続ける」など）。
それ以外はカテゴリ例外にメッセージを付けて送出する。

```python
raise ExcelError(f"シート「{name}」が見つかりません。存在するシート: {sheets}")
```

- `ComkenError` の直下に新しいカテゴリを増やさず、`ExcelError` / `CSVError` / `SalesforceError` などに置く
- **統合・削除の前に、利用側プロジェクトを grep する。** comken の中で送出されていないだけでは「未使用」と判断しない
- 統合したら旧名は残さず削除する（別名も警告も付けない）

---

## 12. 品質確認

変更したら Ruff・フォーマット・pytest（Markdown のリンク検査を含む）を動かす。
結果の件数や監査日は、すぐ古くなるので文書に書かない。

- **コミットは、検査の終了コードが 0 のときだけ行う。** `ruff check . | tail` のようにパイプでつなぐと、
  `tail` の終了コードが返り、失敗していても次のコマンドへ進む
- **ライブラリ本体に、テストのためだけのコードを置かない**（`_reset_*`・`*_for_test`・テスト用の引数や別名）。
  キャッシュなどの初期化は、テスト側（`tests/state_reset.py`）が内部の変数を直接戻す

次の境界はモックだけでは保証できない。変更したリリースでは実機で確かめる。

- Excel / Access / Outlook の COM の差異、Office の版差、権限、ファイルロック
- Selenium と EdgeDriver の版差、ポップアップ、証明書、ダウンロードの完了判定
- Salesforce の組織ごとの権限、ECA のレスポンス項目、API 制限
- DPAPI の Windows ユーザー・PC 間の非互換性

---

## 13. コードを読む順番

1. 規約（共通・Python・この文書）
2. `exceptions/` → `core/dates.py` → `core/files/` — 依存の少ない基盤とエラー文の方針
3. `runtime.py` → `core/config/` → `core/logger/` — 実行モード・設定・ログ
4. `toolbox/csv/file.py` → `toolbox/excel/workbook.py` → `sheet.py` → `table.py` — 一番よく使われる部分
5. `toolbox/windows/handler.py` — OS に依存する処理
6. `toolbox/browser/` — 先に [設計書「8. ブラウザ内部設計」](ARCHITECTURE.md#8-ブラウザ内部設計) の図を読み、
   `sitebase.py` → `options.py` → `sites/` → `management/sessions.py` → `page/`（本体は `model.py`）

どのファイルも同じ並び順（[Python 15 章](CONVENTIONS_PYTHON.md#15-モジュール内の並び順)）なので、
**先頭の docstring と主役のクラスの docstring だけで全体像がつかめる。**

動く例は [examples/README.md](../examples/README.md)、設計の理由は [HISTORY.md](HISTORY.md) にある。
