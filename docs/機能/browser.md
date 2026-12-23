# ブラウザ操作

[README（ドキュメントの入口）へ戻る](../../README.md)

Edge を自動で動かして、社内システムから情報を取ったり入力したりする。

- 「まず動かす」と「新しい社内システムを追加する手順」を読めば、1 サイトの自動化は書ける
- エラーが出たら「よくあるつまずき」へ
- 引数・戻り値・例外の詳しい説明は docstring にある

## まず動かす

```python
from .sites.kintai import Kintai

with Kintai() as kintai:
    home = kintai.go_login().login("user01", "password")
    unfilled = home.unfilled_days()
    home.enter_attendance(unfilled[0]).save()
```

- **`with` は必須。** ブラウザは `with` に入ったときに起動し、エラーが出ても必ず閉じる。`with` なしで操作すると `BrowserError` になる
- 画面のメソッドは次の画面を返す。変数は、その画面を何度も使うときだけ作る
- `with` の中で例外が出ると、その時点の画面が `logs/error_セッション名_日時.png` に残る。**原因を調べるときは、まずこの画像を見る**

### 複数のサイト・アカウントを使う

```python
with Kintai() as kintai, Keiri() as keiri:
    ...

with Kintai(name="kintai_a") as admin, Kintai(name="kintai_b") as staff:   # 同じサイトを 2 アカウントで
    ...
```

**1 サイトにつき 1 ブラウザを起動する。タブでは分けない。** ダウンロード先・起動オプション・ログイン状態がブラウザ単位で
決まるため。`NAME`（または `name=`）ごとに次の 3 つが分かれる。同じ名前を同時に 2 つ開くと `BrowserError` になる。

| 分かれるもの | 置き場所 |
|---|---|
| ダウンロードフォルダ | `DOWNLOAD_DIR/kintai/` |
| ログイン状態 | `PROFILE_ROOT/kintai/` |
| エラー画面 | `logs/error_kintai_20260803_101500.png` |

---

## 新しい社内システムを追加する手順

**`comken/toolbox/browser/sites/_雛形/` をコピーし、`# ★書き換える:` の行を直す。** 書き方の見本は `sites/cms/` にある。

### 1. ファイルを作る

**1 サイト = 1 フォルダ**にし、そのサイトのものを全部入れる。消すときもフォルダを 1 つ消せば終わる。

```
src/sites/kintai/
  site.py               ← サイトクラスと起動オプション
  pages/
    kintai_page.py      ← このサイトの画面に共通のもの
    login_page.py       ← 画面ごと
    home_page.py
```

最初はプロジェクト側に置く。ライブラリへ移す基準と `OWNER` の書き方は
[規約](../CONVENTIONS.md#10-サイト組織クラスを昇格させる基準)。ライブラリ側の `sites/` は自動で登録される
（`NAME` が空のものと、`_` で始まるものは除く）。

### 2. サイトクラスを ``site.py`` に書く

```python
from comken.toolbox.browser import BrowserOptions, SiteBase

from .pages.login_page import LoginPage


class KintaiOptions(BrowserOptions):
    """変えたい項目だけ上書きする（既定のままでよければ、このクラスは要らない）。"""

    DOWNLOAD_DIR = r"C:\作業\downloads"
    WAIT_SECONDS = 20


class Kintai(SiteBase):
    """勤怠システム。"""

    NAME = "kintai"
    BASE_URL = "https://kintai.example.co.jp"
    OPTIONS = KintaiOptions
    OWNER = "勤怠 / 担当者"

    def go_login(self) -> LoginPage:
        """ログイン画面を開く。"""
        return self.to(LoginPage).go("/login")
```

ブラウザの設定は config.ini に書かず、ここに書く。項目は `print(BrowserOptions())` で一覧できる（既定と違うものに `*`）。
パスは絶対パスで書く（[ブラウザが起動しない](#ブラウザが起動しないbrowsererror)）。

### 3. 画面のクラスを書く

```python
from comken.toolbox.browser import Locator, SitePage


class KintaiPage(SitePage):
    """勤怠システムの画面に共通。全画面のクラスがこれを継承する。"""

    BASE_URL = "https://kintai.example.co.jp"
    ERROR_MESSAGE = Locator.css(".alert-danger")


class HomePage(KintaiPage):
    ATTENDANCE_MENU = Locator.css("a[href='/attendance']")

    def go_attendance(self) -> "AttendancePage":
        """メニューの「勤怠」を押して遷移する。"""
        from .attendance_page import AttendancePage

        self.click(self.ATTENDANCE_MENU)
        return self.to(AttendancePage)
```

| 決まり | 理由 |
|---|---|
| セレクターはクラスの先頭にまとめる | 画面が変わったとき、直す場所が 1 か所で済む |
| 画面が変わるメソッドは `go_〇〇()` とし、次の画面のクラスを返す | コードがそのまま遷移図になり、行ける先が補完に並ぶ |
| 遷移先の import は、いつもメソッドの中に書く（型だけ先頭の `TYPE_CHECKING` で読む） | 画面どうしが互いを参照しても壊れない |
| 遷移は基本クリック。`go("/path")` はログイン画面など URL が安定した入口だけ | 社内システムは URL を直接開けないことが多い |
| 遷移のあとに待ちを書かない | 次の画面の最初の操作が、要素を自動で待つ。完了を確かめたいときだけ `wait_visible()` |

`to()` は画面のクラスを切り替えるだけで、ブラウザは動かさない。

### セレクターの選び方

`Locator.id` → `name` → `css` → `link_text` → `partial_link_text` → `xpath` の順に、使えるものを使う。

- リンクを文字で探すときは `link_text` を使う。xpath の `text()` は `<a><span>検索</span></a>` に一致しない
- 絶対 XPath（`/html/body/div[3]/...`）は使わない。要素が 1 つ増えただけで壊れる

### 値を読む・一覧表を扱う

| やりたいこと | 使うもの | 待つか |
|---|---|---|
| 表示された文字を読む | `read_text(LOC)` | 表示されるまで待つ |
| 出ているかもしれない文字を読む（無ければ空文字） | `read_text_if_shown(LOC)` | 待たない |
| エラー表示があれば例外にする | `raise_if_shown(LOC, 例外)` | 待たない |
| 全行の文字を読む | `read_texts(ROWS)` | |
| 件数を数える・有無を見る | `count_elements(ROWS)` / `has_element(LOC)` | **待たない** |
| 何番目かを押す | `click(BUTTONS, index=2)` | |
| 行の中を操作する | `find_elements(ROWS)` | 1 件も無いと `ElementNotFoundError` |

- **待たないものを読み込み中に呼ぶと、「まだ出ていない」を「0 件」と読み違える。** 先に `wait_visible(TABLE)` で表が出るのを待つ
- 押すたびに一覧が作り直される画面では、取っておいた行が無効になる（`StaleElementReferenceException`）。
  `for index in range(page.count_elements(page.ROWS)):` のように、番号で取り直す

```python
def submit_unfilled_rows(self) -> int:
    """未提出の行だけ提出ボタンを押し、押した件数を返す。"""
    submitted = 0
    for row in self.find_elements(self.ROWS):
        if "未提出" in row.text:
            row.find_element(*self.SUBMIT_BUTTON).click()
            submitted += 1
    return submitted
```

---

## ログイン状態を残す

`PROFILE_ROOT` を指定すると、Cookie とログイン状態が `PROFILE_ROOT/<セッション名>/` に残り、次回のログインを省ける
（シークレットモードは自動で無効になる）。ログインが要るかどうかは画面で判定する。

```python
def ensure_login(self, user_id: str, password: str) -> "HomePage":
    """ログイン済みならそのまま、未ログインならログインして HomePage を返す。"""
    from .home_page import HomePage

    self.go("/")
    if self.has_element(self.USER_ID):
        return self.login(user_id, password)
    return self.to(HomePage)
```

## ログイン失敗まわり（期限切れ・認証エラー・非同期の揺れ）

パスワードの期限切れ・ID やパスワードの間違い・表示が遅れて出る画面への対処は、
`comken/toolbox/browser/sites/ams/pages/` の `login_page.py` と `change_password_page.py` に実装例がある。
新しいパスワードを DPAPI へ保存するところまでは [パスワードの変更](credentials.md#パスワードの変更)。

次のメソッドは、ログイン以外のフォーム送信でも使える。

| メソッド | すること |
|---|---|
| `click_if_present()` | あれば押し、無ければ何もしない |
| `wait_for_result()` | 「URL が変わる」か「エラーが出る」の早い方まで待つ |
| `raise_if_shown()` | エラーが出ていれば例外にする |

---

## ファイルをダウンロードする

```python
from comken.core.files import move_file

with Kintai() as kintai:
    kintai.to(HomePage).export_csv()
    files = kintai.downloads.wait()              # ダウンロードが終わるまで待つ
    move_file(files[0], r"C:\作業\output")       # with の中で移動する
```

- `DOWNLOAD_DIR` を指定しないと一時フォルダが使われ、**`with` を抜けると消える**
- **`wait()` を同じブラウザで 2 回呼ばない。** 2 回目は、1 回目に見つけたファイルも返す。何件も続けて落とすなら、
  URL を requests で直接取る形にする（実例は `sites/salesforce/base.py` の `export_reports()`）

## 複数ページをまとめて開く（`load_many`）

同じサイトの大量の URL を見て回るとき、先に何枚か開いて待ち時間を重ねる。ログインは 1 回で済む。

```python
with Site() as site:
    for url in site.session.load_many(report_urls, ready=ReportPage.TABLE, max_open=10):
        rows = ReportPage(site.session).rows()     # そのページのタブに切り替わっている
        save(url, rows)
```

- **`ready`（読み込めた目印の要素）は必ず渡す。** 省略すると、表が空のまま次へ進むことがある
- 返る順は、読み込みが終わった順。時間内に開けなかったページは、警告をログに出して飛ばす
- `max_open` を増やすと速くなるが、メモリとサイトの負荷も増える

---

## Box（box.com）を操作する

API は使わず、画面を操作する（`comken/toolbox/browser/sites/box/`）。
ログインからアップロードまでの例は `examples/advanced/box_upload/run.py`。

```python
from pathlib import Path

from comken.toolbox.browser.sites.box.site import Box

with Box() as box:
    box.login()   # 「サインインで続行」を押し、2 段階認証は人が済ませるまで待つ
    box.upload(Path(r"C:\作業\報告.xlsx"), ["2026年", "12月"])   # 無いフォルダは作る

    folder = box.go_folder("123456789")
    folder.download("元データ.csv")
    folder.move("報告.xlsx", ["2026年", "12月"])
```

| 操作 | 呼び出し |
|---|---|
| フォルダ・ファイルを開く | `box.go_folder(ID)` / `box.go_file(ID)` / `folder.open_folder(名前)` |
| 中身を見る | `folder.items()` / `folder.find(名前)` |
| 置く・取る | `folder.upload(パス)` / `folder.download(名前)` |
| フォルダを作る | `folder.create_folder(名前)` |
| 移す | `folder.move(名前, 移動先)` |
| ゴミ箱へ移す（完全には消さない） | `folder.delete(名前)` |

- 置き場所・移動先は「すべてのファイル」から順にたどるフォルダ名の並び。空ならその直下
- **同じ名前のファイルは、確認なしで新しいバージョンになる**（旧版は Box の履歴に残る）
- アップロードは「完了」が出るまで待つ。失敗や、完了を確かめられないときはエラーになる
- 移動先が見つからないときは、移動せずにエラーで止まる
- HEADLESS では 2 段階認証を承認できない。また、窓の幅が狭いとダウンロードボタンが消えるので `WINDOW_SIZE = "1600,1024"` のように広げる
- 会社の Box が独自の URL のときは、継承して `BASE_URL`・`NAME`（`"box"` 以外）・`OWNER` を書く

**ログイン後の画面では確かめていない。** セレクターは 2026-12-16 に、公開フォルダの画面と Box の配信コードから決めた。
特に「新規」「アップロード」「…」のボタンとメニュー、移動先を選ぶダイアログ（新しい方の形には未対応）は未確認。
合わないときは `pages/` の各クラスの先頭の定数を直す。

---

## よくあるつまずき

### 要素が見つからない（`ElementNotFoundError`）

どのセレクターで失敗したかは、エラーの本文に出る。上から順に疑う。

| 順 | 原因 | 直し方 |
|---|---|---|
| 1 | 画面が変わった | F12 で実際の HTML を見て、セレクターを直す |
| 2 | iframe の中にある | `with page.frame(LOC):` の中で操作する（抜けると元へ戻る） |
| 3 | 前の画面から移りきっていない | `wait_visible()` で目印の要素を待つ |
| 4 | 単に遅い | `WAIT_SECONDS` を伸ばす |

### 別タブが開いてしまう

```python
page.click(page.REPORT_LINK)         # ここで別タブが開く
with session.popup_tab():            # 開いたタブへ移る
    session.save_screenshot("report.png")
# ← 別タブを閉じて、元のタブへ戻る
```

### ブラウザが起動しない（`BrowserError`）

| 原因 | 直し方 |
|---|---|
| Edge だけが更新され、`msedgedriver.exe` が古い | `DRIVER_PATH` の `msedgedriver.exe` を Edge と同じバージョンに差し替える（自動では更新しない） |
| 「上書きできません」と出る | 別の実行がドライバーをつかんでいる。実行中の自動化を全部終わらせる |
| バージョンは合っているのに「合わない」と出る | `PROFILE_ROOT` などが相対パスになっている。`project_dir()`（`comken.core.files`）などで絶対パスにする |

---

## やってはいけないこと

| やらないこと | 代わりに |
|---|---|
| `time.sleep(3)` で待つ | `wait_visible(LOC)` で待つ |
| `selenium` を直接 import する | `Page` のメソッドを使う。無ければ下の「逃げ道」 |
| セレクターをメソッドの中に書く | クラスの先頭の定数にまとめる |
| ID・パスワードをコードや config.ini に書く | DPAPI に登録し、`Credentials` で読む（[認証情報](credentials.md)） |

## `Page` に用意されていない操作をするとき

| 逃げ道 | 使う場面 |
|---|---|
| `find_element(LOC)` / `find_elements(LOC)` | selenium の `WebElement` をそのまま使いたい |
| `execute_script(js, *args)` | JavaScript でしかできない操作 |
| `self.session.raw` | `ActionChains`（右クリックなど）に渡す WebDriver が要る。このときだけ selenium を import してよい |

```python
from selenium.webdriver.common.action_chains import ActionChains

class ReportPage(SitePage):
    ROW_MENU_BUTTON = Locator.css(".row-menu")

    def open_row_context_menu(self, row_index: int) -> None:
        """行の右クリックメニューを開く（Page に無い操作なので逃げ道を使う）。"""
        element = self.find_elements(self.ROW_MENU_BUTTON)[row_index]
        ActionChains(self.session.raw).context_click(element).perform()
```

同じ逃げ道をコピーで増やさない。1 つのプロジェクトだけならその画面クラスのメソッドにし、
複数のサイトで要るなら comken の `Page` に足す。

---

## 関連

- [設計書「ブラウザ」](../ARCHITECTURE.md#ブラウザ) — 設計の理由
- [エラー対応ガイド](../ERRORS.md#ブラウザedge-自動操作のエラー) — エラー名から対処を引く
