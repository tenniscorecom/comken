# ブラウザ操作

[README（ドキュメントの入口）へ戻る](../../README.md)

Edge を自動で動かして、社内システムから情報を取ったり入力したりするための仕組み。

**この文書の読み方**
- 「まず動かす」だけ読めば、1サイトの自動化は書ける
- サイトが増えたら「サイトを増やす」へ
- エラーが出たら「よくあるつまずき」へ

---

## 考え方

**1サイトにつき1ブラウザを起動する。タブでは分けない。**

タブで複数サイトを扱うと、次のものがすべてブラウザ単位で共有されてしまう:

| ブラウザ単位で決まるもの | タブで分けると起きること |
|---|---|
| ダウンロード先フォルダ | サイトAのCSVがサイトBのフォルダに落ちる |
| 起動オプション（証明書の扱い、ヘッドレス） | サイトごとに変えられない |
| ログイン状態 | 同じサイトを2アカウントで開けない |

ブラウザを分ければ、これらはすべてサイトごとに独立する。
メモリは1つあたり 200〜400MB 増えるが、社内システムを数個扱う程度なら問題にならない。

### Salesforce の組織クラスと同じ形

サイトごとにクラスを作って固有の値をそこへ集める、という骨格は
[Salesforce の組織クラス](salesforce.md#クラス設計)とまったく同じ。
片方を読んでいれば、もう片方は形を知っているだけで読める。

| | Salesforce | ブラウザ |
|---|---|---|
| 土台（直接は使わない） | `SalesforceBase` | `SiteBase` |
| 対象ごとのクラス | `Solution(SalesforceBase)` | `Kintai(SiteBase)` |
| 固有の値の置き場 | `DOMAIN_URL` / `CREDENTIAL_PREFIX` / `OWNER` | `NAME` / `BASE_URL` / `OPTIONS` / `OWNER` |
| 機能は継承せず持たせる | `.auth` / `.report` / `.metrics` | `.to(画面クラス)` で画面を作る |
| 単体で使う入口 | `with Solution() as sf:` | `with Kintai() as kintai:` |
| 複数まとめて扱う入口 | `sites/` の `site_for()` | `with A() as a, B() as b:` で2つ並べるだけ |
| 画面／機能の分割 | `.report` / `.metrics` | `Page` のサブクラス |

`OWNER` は「プロジェクト名 / 担当者」の形式で必ず書く（起動時に検査される）。
ライブラリへ昇格したクラスは `OWNER = "comken"` にする。昇格の基準は
[コーディング規約](../CONVENTIONS.md#10-サイト組織クラスを昇格させる基準) を参照。

**ブラウザ自体は継承しない。** サイトクラスがブラウザを継承する書き方
（`class 勤怠(Chrome)` のような形）もあるが、そうすると
ログイン状態や現在のページといった**状態がクラス側に載る**。
同じサイトを2つ同時に開いた瞬間に壊れる。
`SitePage` はセッションを**持つ**だけなので、同じサイトの2アカウントでも並べられる。

---

## まず動かす

1サイトだけなら、**サイトクラスをそのまま `with` に置く**。

```python
from .sites.kintai import Kintai


def main() -> None:
    with Kintai() as kintai:
        login_page = kintai.go_login()
        home = login_page.login("user01", "password")
        print(home.unfilled_days())
```

`go_login()` でログイン画面へ、`login(...)` で次の画面へ。
**変数名も画面の名前になる**ので、いまどこにいるかが読める。
`LoginPage(session)` のように画面クラスへセッションを渡し直す必要はない。
起動の形は Salesforce の `with Solution() as sf:` と同じ。

1行に繋げてもよい。一度きりの流れなら、こちらが短い。

```python
with Kintai() as kintai:
    print(kintai.go_login().login("user01", "password").unfilled_days())
```

途中の画面を変数に取れば、そこから何度も操作できる。

```python
with Kintai() as kintai:
    home = kintai.go_login().login("user01", "password")
    unfilled = home.unfilled_days()
    home.enter_attendance(unfilled[0]).save()
```

**変数は「そこから何度も呼ぶとき」だけ作る。** 一度きりなら繋げて書く。
どの画面にいるかはメソッド名と戻り値の型で分かるので、変数名で管理しなくてよい。

`with` を抜けるとブラウザは必ず閉じる。途中でエラーが出ても閉じる。

**`with` は必須。** 起動は `with` の中だけで起きる。`SiteBase()` を作っても
`with` に入れなければブラウザは起動せず、`.session` も `None` のまま。

```python
kintai = Kintai()              # 起動しない（session は None）
kintai.go_login()              # ← BrowserError（ブラウザは起動していない）
```

`with` を入れないと `with` の中で例外が出たときに Edge のプロセスが残り続け、
次の実行で「ドライバーを上書きできない」といった別の問題を生む。
`with` を付けて書き直せばよい。

---

## サイトを増やす

`with` を1行足すだけ。ほかは何も変わらない。

```python
with Kintai() as kintai, Keiri() as keiri:    # ← 増えるのはこの行だけ
    unfilled = kintai.go_login().login(USER, PW).unfilled_days()
    pending = keiri.go_login().login(USER, PW).pending_rows()
```

サイトクラスの `NAME`（`"kintai"`）は、次の3つを分ける鍵になる:

| 分かれるもの | 置き場所 |
|---|---|
| ダウンロードフォルダ | `DOWNLOAD_DIR/kintai/` |
| ログイン状態 | `PROFILE_ROOT/kintai/` |
| ログ・エラー画面 | `logs/error_kintai_20260803_101500.png` |

同じサイトに2つのアカウントでログインしたいときも、名前を分ければ混ざらない:

```python
with Kintai(name="kintai_a") as a, Kintai(name="kintai_b") as b:
    a_admin = a.go_login().login(ADMIN_USER, ADMIN_PW)
    b_staff = b.go_login().login(STAFF_USER, STAFF_PW)
```

`name=` を付けるとセッション名が分かれる。URL やセレクターは継承されるので、
書くのは変える箇所だけ。同じ `NAME`（または同じ `name=`）を2つ同時に開こうとすると
`BrowserError` になるので、起動の直前にログを見ればその場で気付ける。

---

## 新しい社内システムを追加する手順

**まず `comken/templates/サイト/` をコピーすると早い。** 中に 1サイト分の雛形
（サイトクラス・ログイン画面・ログイン後の画面）が入っていて、`# ★書き換える:` の
行だけ直せば使える。下の「1〜4」は「何を書けばよいか」の説明なので、雛形と
突き合わせて読むこと。

### 1. ファイルを作る

**1サイト＝1フォルダにして、そのサイトのものを全部その中に入れる。**

```
src/
  sites/
    kintai/                 ← このフォルダだけ見れば勤怠のことが分かる
      site.py               ← サイトクラス＋このサイトの BrowserOptions
      pages/
        kintai_page.py      ← このサイトの画面に共通（セレクター・共通処理）
        login_page.py       ← 画面ごと
        home_page.py
    keiri/                  ← 別のサイトはまるごと別フォルダ
      site.py
      pages/
```

サイト名が出てくるのは**フォルダ名の1回だけ**。`sites/` と `pages/` を並べて
サイト名を2箇所に書く形にすると、増やすときも消すときも2箇所を触ることになる。
**サイトを1つ消すなら、フォルダを1つ消せば終わり**にしておく。

`python -m comken init` が作る雛形には `src/sites/` は**含まれていない**。ブラウザ操作を使う
プロジェクトでは、この節の形に合わせて `src/sites/<サイト名>/` を自分で追加する
（雛形は `comken/templates/サイト/` にあり、書き方の見本はライブラリ側の
`comken/toolbox/browser/sites/cms/` にある）。
サイトを増やすには、`src/sites/<サイト名>/` を隣にもう1つ作るだけ。

**ライブラリ側の `SITES` は自動登録される** — `comken/core/discovery.py` の
`find_subclasses()` が `comken/toolbox/browser/sites/` 配下の全サブパッケージから
`SiteBase` サブクラスを自動収集する。**`NAME` を空のままにしない**こと
（空だと土台クラス扱いで除外される）。ファイル・フォルダ名が `_` で始まるものも
除外される（雛形置き場）。`SiteBase._check_not_in_library()` がプロジェクト側と
の `NAME` 衝突を起動時に `BrowserError` で止めるので、同じ `NAME` のクラスを
1つのプロセス内に2つ作らないこと。

**サイトクラスと画面共通クラスは別物。** サイトクラスは「どのサイトか」を表し、
画面共通クラスは「その画面群に共通の操作」を持つ。

```mermaid
classDiagram
    direction LR
    SiteBase <|-- Kintai : site.py
    SitePage <|-- KintaiPage : pages/kintai_page.py
    KintaiPage <|-- LoginPage
    KintaiPage <|-- HomePage
    Kintai ..> LoginPage : go_login() で作る
    LoginPage ..> HomePage : login() で作る
```

`<|--` は継承、点線は「メソッドの戻り値としてその画面クラスを作る」を表す。

### 2. サイトクラスを ``site.py`` に書く

**起動オプション（``OPTIONS``）は既定のままでよければ書かなくてよい。**
変えたいときだけ、同じ ``site.py`` に ``〇〇SiteOptions`` を作って
``OPTIONS = 〇〇SiteOptions`` を ``〇〇Site`` に置く（フォルダが同じなら
ファイルを分ける理由が無い）。設定できる項目は ``print(BrowserOptions())`` で
一覧できる（既定値との差分に `*` が付く）。

ブラウザ設定は **config.ini ではなくこのファイル（サイト側の Python）** に書く。
「環境で変わる非機密の値」ではなく「コードの一部」として扱うため。

**ここが利用側の入口になる。** 固有の値と、最初にやる操作をここへ集める。

```python
from comken.toolbox.browser import SiteBase

from .pages.login_page import LoginPage


class Kintai(SiteBase):
    """勤怠システム。"""

    NAME = "kintai"
    BASE_URL = "https://kintai.example.co.jp"
    OWNER = "勤怠 / 担当者"

    # 画面の操作はここに書かない。画面クラスの仕事にする
```

オプションを変えたいとき（ダウンロード先・待ち時間・ログイン状態の保持など）は
同じ ``site.py`` に ``KintaiOptions`` を足す:

```python
from comken.toolbox.browser import BrowserOptions, SiteBase

from .pages.login_page import LoginPage


class KintaiOptions(BrowserOptions):
    """このサイトの BrowserOptions。変えたい項目だけ上書きする。"""

    DOWNLOAD_DIR = r"C:\作業\downloads"
    WAIT_SECONDS = 20


class Kintai(SiteBase):
    """勤怠システム。"""

    NAME = "kintai"
    BASE_URL = "https://kintai.example.co.jp"
    OPTIONS = KintaiOptions
    OWNER = "勤怠 / 担当者"
```

**行ける画面は `go_〇〇()` で書く。**

```python
class Kintai(SiteBase):
    NAME = "kintai"
    BASE_URL = "https://kintai.example.co.jp"
    OWNER = "勤怠 / 担当者"

    def go_login(self) -> LoginPage:
        """ログイン画面を開く。"""
        return self.to(LoginPage).go("/login")
```

`go_〇〇()` があるものにしか行けない、と**コードが遷移図になる**。
書く量は増えるが、増えた分だけ「ここからどこへ行けるか」が確定する。

飛び方（URL を直接開くか、画面のリンクを押すか）はメソッドの中に隠す。
呼ぶ側からはどちらも同じに見える。

### 3. 画面に共通のクラスを作る

```python
from comken.toolbox.browser import Locator, SitePage


class KintaiPage(SitePage):
    """勤怠システムの画面に共通。全画面クラスはこれを継承する。"""

    BASE_URL = "https://kintai.example.co.jp"

    ERROR_MESSAGE = Locator.css(".alert-danger")

    def error_message(self) -> str:
        """画面上部のエラー表示を返す。"""
        return self.read_text(self.ERROR_MESSAGE)
```

### 4. 画面ごとのクラスを作る

セレクターは**クラスの先頭にまとめる**。画面の HTML が変わったとき、直す場所が一箇所に集まる。

```python
from comken.toolbox.browser import Locator

from .kintai_page import KintaiPage


class LoginPage(KintaiPage):
    USER_ID = Locator.id("userId")
    PASSWORD = Locator.id("password")
    LOGIN_BUTTON = Locator.css("button[type='submit']")

    def login(self, user_id: str, password: str) -> "HomePage":
        """ログインして HomePage を返す。"""
        from .home_page import HomePage

        self.go("/login")
        self.input(self.USER_ID, user_id)
        self.input(self.PASSWORD, password)
        self.click(self.LOGIN_BUTTON)
        return self.to(HomePage)
```

遷移先の import は常にメソッドの中に置き、モジュール先頭では `TYPE_CHECKING` の中だけで
import する（`from __future__ import annotations` と組み合わせる）。**今その画面同士が
循環しているかどうかは毎回判断しない** — 一律この形にしておけば、後から別の画面が
追加でお互いを参照するようになっても壊れない。

**画面が変わるメソッドは、遷移先の画面クラスを返す。** 呼ぶ側が画面の流れを
コードのまま追えるようになる。

画面から画面へのリンクも `go_〇〇()` で書く。**その画面から行ける先だけが並ぶ**ので、
補完を見れば「ここから次はどこへ行けるか」が分かる:

```python
class HomePage(KintaiPage):
    ATTENDANCE_MENU = Locator.css("a[href='/attendance']")

    def go_attendance(self) -> "AttendancePage":
        """勤怠入力画面へ移る。"""
        from .attendance_page import AttendancePage

        self.click(self.ATTENDANCE_MENU)
        return self.to(AttendancePage)
```

`to()` は行き先の型を切り替えるだけで、ブラウザは動かさない。
実際に動かすのは `go("/path")` かリンクのクリックで、**それを `go_〇〇()` の中に隠す**。
呼ぶ側は「URL で飛ぶのか、押して飛ぶのか」を知らなくてよい。

```python
home = LoginPage(session).login(user_id, password)
days = home.go_attendance().unfilled_days()
```

メソッドをたどると、そのまま画面の遷移図になる:

```mermaid
flowchart LR
    site["Kintai"] -->|"go_login()"| login["LoginPage"]
    login -->|"login(ID, パスワード)"| home["HomePage"]
    home -->|"go_attendance()"| att["AttendancePage"]
    att -->|"unfilled_days()"| data["未入力の日の一覧"]
```

### ボタン遷移の書き方

**社内システムの画面遷移は、ほとんどがボタン／リンクのクリックで、URL 直アクセスは少数派。**
セッション付きの遷移用トークンが URL に乗っている、遷移が POST や JS で行われる、
そもそもパスが公開されていない、といった理由で `go("/path")` が使えないことが多い。
`go_〇〇()` の中身は**既定でクリック、URL がわかっていて安定しているときだけ `go()`** で組み立てる。

型は「まず動かす」節の `go_login()`（URL 直アクセス）と同じ形だが、中身がクリックに変わるだけ:

```python
class HomePage(KintaiPage):
    ATTENDANCE_MENU = Locator.css("a[href='/attendance']")

    def go_attendance(self) -> "AttendancePage":
        """メニューの「勤怠」を押して遷移する。"""
        from .attendance_page import AttendancePage

        self.click(self.ATTENDANCE_MENU)
        return self.to(AttendancePage)
```

**書き方の骨格は3行で固定**: ①押す対象を `Locator` で用意（クラス先頭）→
②`self.click(LOC)` で押す → ③遷移先の画面クラスを `self.to(NextPage)` で返す。
ボタンがリンク（`<a>`）でもフォーム送信ボタンでも書き方は変わらない
（`click()` は押すだけで、遷移方式の違いは意識しなくてよい）。

**`go()` を使ってよいのは、URL 自体が入口として安定しているとき**（ログイン画面・
ブックマーク可能なトップページなど）。それ以外（一覧の詳細行・確認ダイアログの
「はい」・タブ切り替えなど）は基本クリックにする。判断に迷ったら**押して確かめられる
ボタンがあるならクリックを選ぶ**——URL は実装都合で変わりやすいが、ボタンは
画面がある限り押せる。

遷移後の読み込みが重い画面では、`click()` の直後に `to()` を返すだけでよい。
次の画面の最初の操作（`login()` の `input()` など）が対象要素を自動で待つため、
`go_〇〇()` 側で明示的に `wait_visible()` を挟む必要は基本的にない。
遷移そのものの完了を確認したいとき（次の画面を使わずに終わる場合など）だけ、
`go_〇〇()` の中で目印の要素を `wait_visible()` してから返す。

### セレクターの選び方

上から順に、使えるものを使う。

| 順 | 書き方 | 備考 |
|---|---|---|
| 1 | `Locator.id("userId")` | いちばん壊れにくい |
| 2 | `Locator.name("userId")` | 入力欄はこれが使えることが多い |
| 3 | `Locator.css("table tr .name")` | id / name が無いとき |
| 4 | `Locator.link_text("検索")` | `<a>` をリンクテキスト完全一致で探すとき |
| 5 | `Locator.partial_link_text("検索")` | `<a>` をリンクテキスト部分一致で探すとき |
| 6 | `Locator.xpath("//button[text()='検索']")` | 最終手段。`<a>` 以外を文字で探すときや、それでも無理なとき |

`link_text` / `partial_link_text` は `<a>` の可視テキスト全体（子要素込み）を比較する。
`xpath("//a[text()='...']")` は直下のテキストノードにしか一致しないため、
`<a><span>検索</span></a>` のように文字が子要素に入っていると素通りする。
リンクを文字で探すときは xpath より先にこちらを検討する。

絶対 XPath（`/html/body/div[3]/...`）は使わない。画面に1つ要素が増えただけで壊れる。

### 一覧表を扱う

上から順に、やりたいことに合うものを選ぶ。

| やりたいこと | 書き方 |
|---|---|
| 全行の値を読む | `page.read_texts(page.ROW_NAMES)` |
| 件数だけ知りたい | `page.count_elements(page.ROWS)`（0件でもエラーにならない） |
| 何番目かをクリック | `page.click(page.EDIT_BUTTONS, index=2)` |
| 行ごとに中身を見て操作する | `page.find_elements(page.ROWS)` |

行の中をさらに探すときだけ `elements()` を使う。行の WebElement から絞り込む:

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

`elements()` は1件も無いと `ElementNotFoundError` になる。
0件がありうる場面では、**表そのものが出るのを待ってから件数を数える**:

```python
def unfilled_names(self) -> list[str]:
    """未提出者の名前を返す。1件も無ければ空リストを返す。"""
    self.wait_visible(self.TABLE)      # 表が描画されるまで待つ
    if self.count_elements(self.ROWS) == 0:     # count は待たないので、先に上の行が要る
        logger.info("対象の行がありません")
        return []
    return self.read_texts(self.ROW_NAMES)
```

`count_elements()` と `has_element()` は**その場で数えるだけで待たない**。
読み込みが終わる前に呼ぶと、「まだ描画されていない」を「0件だった」と読み違える。

なお、行が動的に増減する画面では、クリックのたびに一覧が作り直されて
掴んでいた WebElement が無効になることがある（`StaleElementReferenceException`）。
その場合は毎回取り直す形にする:

```python
for index in range(page.count_elements(page.ROWS)):
    page.click(page.EDIT_BUTTONS, index=index)
```

---

## ログイン状態を残す

`PROFILE_ROOT` を指定すると、Cookie とログイン状態がフォルダに残り、
次回の実行でログインを省ける。

```python
class KintaiOptions(BrowserOptions):
    PROFILE_ROOT = r"C:\作業\browser_profiles"
```

- 実際に使われるのは `PROFILE_ROOT/<セッション名>/` で、サイトごとに自動で分かれる
- シークレットモードは自動的に無効になる（Cookie を残さないため両立しない）
- ログインが必要かどうかは画面で判定する。「ログイン画面が出ていたらログインする」と書く

```python
def ensure_login(self, user_id: str, password: str) -> "HomePage":
    """ログイン済みならそのまま、未ログインならログインして HomePage を返す。"""
    from .home_page import HomePage

    self.go("/")
    if self.has_element(self.USER_ID):
        return self.login(user_id, password)
    return self.to(HomePage)
```

---

## ログイン失敗まわり（期限切れ・認証エラー・非同期の揺れ）

パスワード期限切れの変更画面（`ChangePasswordPage`）・単純な認証情報間違い
（`LoginFailedError`）・非同期でボタンや表示が遅れて出るサイトへの対処は、
雛形（`comken/toolbox/browser/sites/ams/pages/login_page.py`・
`change_password_page.py`）に実装済み。
実装の詳細は `LoginPage.login()` / `ChangePasswordPage.submit_new_password()`
を直接読む。DPAPI への反映まで含めた使い方は
[認証情報のパスワードの変更](credentials.md#パスワードの変更) を参照。

`click_if_present()` / `raise_if_shown()` / `wait_for_result()` は
`comken.toolbox.browser.Page`（`SitePage` も継承先）が持つ汎用メソッドで、
`ams` に限らずどのサイトの画面クラスでも使える。ログイン以外の
フォーム送信（例: 検索条件の送信でエラーが出る画面）でも同じ形になりやすい。

---

## ファイルをダウンロードする

ダウンロードフォルダはセッションごとに分かれている。完了待ちは `download_dir.wait()`。

```python
from comken.core.files import move_file

with Kintai() as kintai:
    kintai.to(HomePage).export_csv()
    files = kintai.downloads.wait()                     # .crdownload が消えるまで待つ
    move_file(files[0], r"C:\作業\output")       # with の中で移動する
```

`DOWNLOAD_DIR` を指定していない場合は一時フォルダが使われ、**`with` を抜けると消える**。
残したいファイルは `with` の中で移動しておくこと。

**同じ `download_dir` で `wait()` を複数回呼ばない。** `wait()` は「作成時点で
既にあったファイル」しか除外しないため、2回目以降の呼び出しは1回目に見つけた
ファイルを再び返してしまう。1件ずつ落として次へ進みたい場合は、レポートURLを
直接HTTPで叩くなど、ブラウザのダウンロードフォルダを経由しない方法を検討する
（`comken/toolbox/browser/sites/salesforce/base.py` の `export_reports()` が実例。
Salesforce向けの実装は `toolbox.browser.sites.salesforce` 側に置いている。理由は
`docs/機能/salesforce.md` の「4段目」を参照）。

---

## 複数ページをまとめて開く（`load_many`）

レポート一覧のように、同じサイトの大量の URL を見て回るときに使う。1件ずつ開いて
待つと「読み込み時間 × 件数」かかるが、`load_many()` で先に何枚か開いておくと
待ち時間がブラウザ側で重なるため、全体が大幅に短くなる。

```python
with Site() as site:
    for url in site.session.load_many(report_urls, ready=ReportPage.TABLE, max_open=10):
        rows = ReportPage(site.session).rows()     # そのページのタブに切り替わっている
        save(url, rows)
    # ← 抜けると、開いたタブは全部閉じて元のタブへ戻る
```

- `ready` は**必ず渡す**。省略するとHTMLの読み込み完了だけで「読み込めた」と判断するため、
  画面を描いてから中身を後入れするサイト（Salesforceなど）では表がまだ空でも
  次へ進んでしまう
- `max_open` は同時に開いておくタブの数。増やすほど速くなるが、メモリとサイト側の
  負荷も増える
- ログインは1回で済む。同じブラウザの中でタブを開くだけなので、Cookie も
  二要素認証の記憶も共有される

---

## Box（box.com）を操作する

`comken/toolbox/browser/sites/box/` に Box（https://app.box.com）を操作する
実装を入れてある。API（OAuth アプリ登録）は使わず、ログインはログイン画面の
「サインインで続行」ボタンを押すだけ（ID/パスワードの入力はしない）。

### できること

| 操作 | 呼び出し |
|---|---|
| ログインする | `box.login()` |
| ローカルのファイルをフォルダ名でたどって置く（無いフォルダは作る） | `box.upload(Path("報告.xlsx"), ["2026年", "12月"])` |
| フォルダを開く | `box.go_folder("123456789")` |
| ファイルを開く | `box.go_file("123456789")` |
| フォルダの中身を見る | `folder.items()` / `folder.find("名前")` |
| ファイルをアップロードする | `folder.upload(Path("報告.xlsx"))` |
| フォルダを作る | `folder.create_folder("2026年")` |
| ファイルをダウンロードする | `folder.download("元データ.csv")` |
| ゴミ箱へ移す（完全削除はしない） | `folder.delete("古い.txt")` |
| 別のフォルダへ移す | `folder.move("報告.xlsx", ["2026年", "12月"])` |
| 子フォルダへ移る | `folder.open_folder("2026年")` |

### ログインする

`box.login()` はログイン画面の「サインインで続行」を押したあと、人が2段階認証
（アカウント選択・認証コード・端末承認など）を済ませるまで待つ。ID/パスワードを
入力する処理はない。

```python
from pathlib import Path

from comken.toolbox.browser.sites.box.site import Box

with Box() as box:
    box.login()
    folder = box.go_folder("123456789")
    folder.upload(Path("報告.xlsx"))
    path = folder.download("元データ.csv")
```

2段階認証があるときは、`login()` は送信後に人が承認するまで待つ。画面を表示
しない HEADLESS で起動していると承認できないので、その場合はエラーになる
（`OPTIONS.HEADLESS` を False にして起動し直す）。

`PROFILE_ROOT` を指定するとログイン状態が残るので、2回目以降は「サインインで
続行」を押さずに済む（[ログイン状態を残す](#ログイン状態を残す)）。

会社の Box が独自サブドメイン（https://<社名>.app.box.com など）を使っている
場合は、利用側で継承して `BASE_URL` を書き換える。継承するときは `NAME`（`"box"` 以外）と
`OWNER` も書く（無いと起動時に止まる）。

ログインからアップロードまでを通した例は `examples/advanced/box_upload/run.py`。

### ローカルのファイルを置く

フォルダの ID が分かっていれば `box.go_folder(ID).upload(パス)`。フォルダ名でたどるなら
`box.upload(パス, 置き場所)` を使う。置き場所は「すべてのファイル」から順にたどるフォルダ名の
並びで、無いフォルダはその場で作る（空なら「すべてのファイル」の直下）。ファイルが無いときは、
フォルダを作る前にエラーで止める。

```python
with Box() as box:
    box.login()
    box.upload(Path(r"C:\作業\報告.xlsx"), ["2026年", "12月"])   # すべてのファイル / 2026年 / 12月 に置く
```

同じ名前のファイルが既にあれば、Box が確認なしで新しいバージョンにする（旧版は Box の版履歴に残る）。
アップロードの一覧に「完了」と出るまで待つので、届く前に終わったことにはならない。失敗の表示が出たときと、
完了を確かめられないときはエラーになる。

### 別のフォルダへ移す

`move(名前, 移動先)` は、行の「…」メニューから「移動またはコピー」を開き、ダイアログで
「すべてのファイル」から移動先のフォルダを順に開いて「移動」を押す。移動先は
「すべてのファイル」からたどるフォルダ名の並びで渡す（空なら「すべてのファイル」の直下）。

```python
folder = box.go_folder("123456789")
folder.move("報告.xlsx", ["2026年", "12月"])   # すべてのファイル / 2026年 / 12月 へ
```

移動先のフォルダがダイアログに見つからないときは、「移動」を押さずにエラーで止める
（項目は動かない）。移動先を開き終わる前に「移動」を押すと 1 つ手前のフォルダへ
移ってしまうので、パンくずの末尾が移動先になるまで待ってから押す。

### セレクターの確かめ具合

2026-12-16 に、ログインせずに開ける公開フォルダの画面と、app.box.com が読み込む JavaScript
（配信コード）を見て直した。**ログイン後の画面では確かめていない。**

| 部分 | 根拠 |
|---|---|
| 一覧の行・項目リンク・ページ送り・ファイルのダウンロードボタン | 公開フォルダの実際の画面 |
| フォルダ名の欄と「作成」・ファイルの入力欄・アップロードの完了表示・削除の確認・ログイン済みの目印 | 配信コードの属性 |
| 「新規」「アップロード」「…」の各ボタンとメニューの項目 | 配信コードの文言（日本語）。属性は未確認 |
| 移動先を選ぶダイアログ | 未確認。Box は新旧 2 種類を設定で出し分けていて、新しい方には対応していない（移動せずエラーで止まる） |
| 「サインインで続行」 | 利用者の画面の文言（日本語） |

ファイルのダウンロードボタンは、窓の幅が狭い（800 程度）と画面から消える。HEADLESS で使うときは
`WINDOW_SIZE = "1600,1024"` のように広げる。

画面と合わないときは、各 Page クラスの先頭の定数を直す
（`pages/login_page.py` / `pages/folder_page.py` / `pages/file_page.py`）。

---

## よくあるつまずき

### 要素が見つからない（`ElementNotFoundError`）

エラー本文に、どのセレクターで失敗したかが出る。上から順に疑う。

| 順 | 原因 | 直し方 |
|---|---|---|
| 1 | **画面が変わった** | F12 で実際の HTML を見て、セレクターを直す |
| 2 | **iframe の中にある** | `with page.frame(LOC):` で切り替える |
| 3 | **前の画面から遷移しきっていない** | `wait_visible` で目印の要素を待つ |
| 4 | **単に遅い** | `WAIT_SECONDS` を伸ばす |

```python
with page.frame(page.CONTENT_FRAME):
    page.click(page.SAVE_BUTTON)
# ← 抜けると元の画面へ戻る（中でエラーが出ても戻る）
```

### 別タブが開いてしまう

帳票の印刷画面や「別ウィンドウで開く」リンクの場合。開いてから `popup_tab()` に入る。

```python
page.click(page.REPORT_LINK)         # ここで別タブが開く
with session.popup_tab():            # 開いたタブへ移る
    session.save_screenshot("report.png")
# ← 別タブを閉じて、元のタブへ戻る
```

### ブラウザが起動しない（`BrowserError`）

Windows Update で Edge だけが新しくなり、`msedgedriver.exe` が取り残されると起きる。

comken は自動更新を行わない。**バージョンが合わなくなった場合は、利用者側で
`DRIVER_PATH` の `msedgedriver.exe` を Edge のバージョンに合わせて差し替えてから、
もう一度実行する。**

「上書きできません」と出る場合は、別の実行が `msedgedriver.exe` を掴んだままになっている。
実行中の自動化をすべて終了してから、もう一度実行する。

**メッセージが「バージョンが合わない」でも、Edge自体のバージョンは正しいことがある。**
`PROFILE_ROOT` に相対パス（`./profiles` のような）を設定していると、
`--user-data-dir` に渡る値が相対パスのままになり、msedge.exe 側の作業
ディレクトリ次第でプロファイル初期化に失敗し、実際とは無関係な
バージョン不一致メッセージで落ちることがある。

`DRIVER_PATH`・`DOWNLOAD_DIR` も同じ理由で相対パスだと不安定になりうる
（ブラウザプロセス・ドライバープロセス側の作業ディレクトリは、Pythonの
実行時カレントディレクトリと必ずしも一致しない）。`_resolve_profile_dir()` /
`start_driver()` / `DownloadDir.__init__()` はいずれも絶対パスへ解決してから
渡すようにしてあるが、設定値そのものも絶対パスで書くのが安全
（`comken/core/files` の `project_dir()` などを使う）。

---

## やってはいけないこと

| やらないこと | 代わりに |
|---|---|
| `time.sleep(3)` で待つ | `wait_visible(LOC)` で待つ。速くて確実 |
| `selenium` を直接 import する | `Page` のメソッドを使う。無ければ `Page` に足す |
| `with` を使わずに起動する | 必ず `with Kintai() as kintai:` の中で使う |
| セレクターをメソッドの中に直接書く | クラス先頭の `Locator` 定数にまとめる |
| 絶対 XPath を使う | id / name / css で指定する |
| ID・パスワードをコードや config.ini に書く | 認証情報（DPAPI）に登録し、`Credentials` で読む（[認証情報](credentials.md)） |

---

## `Page` に用意されていない操作をするとき

`click()` / `input()` / `read_*()` / `wait_visible()` など、よくある操作は
`Page` に揃っているが、特殊な画面では足りないことがある。**そのときも
`selenium` を直接 import しない。** `Page`（`EscapeMixin`）が持つ逃げ道を使う:

| 逃げ道 | すること | 使う場面 |
|---|---|---|
| `find_element(LOC)` / `find_elements(LOC)` | selenium の `WebElement` をそのまま返す | `Page` にないメソッド（`WebElement` 独自の操作等）を一時的に呼びたいとき |
| `execute_script(js, *args)` | JavaScript を実行する | ドラッグ&ドロップの代替や、`Page` の操作では届かない DOM 操作 |
| `frame(LOC)` | iframe の中へ切り替える（`with` 文で使う。抜けると自動で元の画面へ戻る） | iframe の中の要素を操作するとき |

例（`Page` にない「要素を右クリックする」を、逃げ道で一時的に実現する）:

```python
from selenium.webdriver.common.action_chains import ActionChains

class ReportPage(SitePage):
    ROW_MENU_BUTTON = Locator.css(".row-menu")

    def open_row_context_menu(self, row_index: int) -> None:
        """行の右クリックメニューを開く（Page に無い操作なので逃げ道を使う）。"""
        element = self.find_elements(self.ROW_MENU_BUTTON)[row_index]
        ActionChains(self.session.raw).context_click(element).perform()
```

**その操作が他の画面・他のサイトでも使えそうなら、逃げ道のまま残さず
`Page`（`comken.toolbox.browser.page.operations` 等）へメソッドとして
足すことを検討する。** 1つのプロジェクトでしか使わないなら、そのプロジェクトの
`Page` サブクラスにメソッドとして生やすだけでよい。サイトをまたいで
何度も同じ逃げ道コードを書いているなら、それは「`Page` に足りない部品」の
サインなので、`comken` 側（ライブラリ）を更新する（`escape.py` の
`find_element()` の docstring にも同じ方針が書いてある: 「よく使うものは
このクラスにメソッドとして足すこと」）。**逃げ道を使ったコードをコピペで
増やさない**のが目的。

---

## API・機能早見

ここまでの説明で使ったクラスとメソッドを、実装時に引ける形でまとめる。

### SiteBase（入口）

**1サイトにつき1ブラウザを起動する。タブでは分けない。**
ダウンロード先・起動オプション・ログイン状態はすべてブラウザ単位で決まるため、
タブで分けるとサイト間で取り違えが起きる。

`SiteBase` を `with` に入れるだけでブラウザが起動する。複数サイトは `with` を
並べるだけ:

```python
from comken.toolbox.browser import SiteBase

class Kintai(SiteBase):
    NAME = "kintai"
    BASE_URL = "https://kintai.example.co.jp"
    OWNER = "..."

with Kintai() as kintai:
    kintai_days = kintai.go_login().login(USER, PW).unfilled_days()

# 複数サイトは with を並べるだけ
with Kintai() as kintai, Keiri() as keiri:
    kintai_days = kintai.go_login().login(USER, PW).unfilled_days()
    keiri_rows = keiri.go_login().login(USER, PW).pending_rows()

# 同じサイトを2アカウントで開くときは name= でセッション名を分ける
with Kintai(name="kintai_a") as a, Kintai(name="kintai_b") as b:
    ...
```

| コンストラクタ引数 | 何をするか |
|---|---|
| `name=` | セッション名の上書き。省略時は `SiteBase.NAME` |
| `download_dir=` | ダウンロード先の固定パス。省略時は `OPTIONS.DOWNLOAD_DIR/<セッション名>` か一時フォルダ |

| メソッド／属性 | 何をするか |
|---|---|
| `.session` | 起動後の `BrowserSession` |
| `.downloads` | ダウンロードフォルダ（`download_dir.wait()` などで完了待ち） |
| `.to(画面クラス)` | `Page` を作って遷移する |
| `.close()` | 起動したブラウザを閉じる（`with` を抜けたのと同じ） |

`SiteBase.NAME`（または `name=`）が、ダウンロードフォルダ・ログイン状態・ログの
ファイル名を分ける鍵になる。同じ名前を2つ同時に開こうとすると `BrowserError`
になるので、起動の直後にログを見れば気付ける。

書いた順に上から動く（同期）のが基本。**複数を同時に動かしたい場合は、
`with` を並べる**。読み込みの待ち時間は `session.load_many()`
（[複数ページをまとめて開く](#複数ページをまとめて開くload_many)）で
ブラウザ側で重ねられる。

---

### BrowserSession（1サイト分のブラウザ）

`with` の中でだけ使える。使わずに操作すると `BrowserError` になる
（エラーで落ちたときにブラウザのプロセスが残り続けるのを防ぐため）。

```python
session.open(url)                    # URL を開く
session.current_url                  # 現在の URL
session.title                        # ページタイトル
session.refresh() / session.back()   # 再読み込み / 戻る
session.save_screenshot()                       # logs/screenshot_セッション名_日時.png に保存
session.save_screenshot("login.png")            # logs/login.png に保存（ファイル名を直接指定）
session.save_screenshot(directory="errors")     # logs/errors/screenshot_セッション名_日時.png（logs/ 配下のサブフォルダ）
session.save_screenshot(directory=r"D:\shots")  # 絶対パスなら logs/ の外にも保存できる
session.download_dir.wait()                     # ダウンロード完了まで待つ

with session.popup_tab():            # 別タブへ移り、抜けるときに閉じて戻る
    session.save_screenshot("report.png")

session.raw.set_window_size(1200, 800)   # ここにない機能は raw（生の WebDriver）から
```

**エラー時の自動スクリーンショット**: `with` の中で例外が発生すると、
その時点の画面が `logs/error_セッション名_YYYYMMDD_HHMMSS.png` に自動保存される。

---

### BrowserOptions（起動オプション）

サイトごとにサブクラスを作り、変えたい項目だけ上書きする。
`SiteBase.OPTIONS` にクラスのまま書けば、セッションごとに別インスタンスが作られる。

```python
# src/browser_options.py（プロジェクト側）
from comken.toolbox.browser import BrowserOptions

class KintaiOptions(BrowserOptions):
    DRIVER_PATH = r"C:\tools\msedgedriver.exe"
    WAIT_SECONDS = 15
    INCOGNITO = False
    START_MAXIMIZED = False          # WINDOW_SIZE と併用不可
    WINDOW_SIZE = "1600,1024"
```

| 項目 | 役割 |
|---|---|
| `DRIVER_PATH` | 使う msedgedriver.exe のパス |
| `PROFILE_ROOT` | ログイン状態を残すフォルダ。指定するとシークレットモードは自動で外れる |
| `DOWNLOAD_DIR` | ダウンロード先。セッション名のサブフォルダに自動で分かれる |
| `WAIT_SECONDS` | 要素待機のタイムアウト秒数 |
| `HEADLESS` | `True` で画面を出さずに動かす |
| `SUPPRESS_EXTERNAL_LOGS` | ドライバーと Edge の標準出力を抑える。調査時だけ `False` にする |

**よく変える項目の書き方**:

```python
from comken.toolbox.browser import BrowserOptions
from comken.toolbox.windows import Paths


class KintaiOptions(BrowserOptions):
    HEADLESS = True                       # 画面を出さずに動かす
    DOWNLOAD_DIR = r"C:\作業\downloads"   # サイト名のサブフォルダへ自動で分かれる
    # 標準のフォルダへ入れるなら Paths を使う（OneDrive で場所が移されていても
    # 実際の場所に付いていける）
    # DOWNLOAD_DIR = Paths.downloads()    # ほかに desktop()
    WAIT_SECONDS = 20                     # 要素待機のタイムアウト秒

    # 指定するとログイン状態が次回も残る（サイトごとに別フォルダへ自動で分かれる）
    PROFILE_ROOT = r"C:\作業\browser_profiles"
```

設定できる項目の一覧と現在値は `print()` で確認できる:

```python
print(BrowserOptions())    # 既定値を表示
print(KintaiOptions())     # 既定値からの変更箇所に * が付く
```

---

### ダウンロード（DownloadDir）

ダウンロードフォルダはセッションごとに分かれている。
Edge がダウンロード中に作る `.crdownload` を監視して完了を判定する。

**`DOWNLOAD_DIR` を指定しない場合は一時フォルダになり、`with` を抜けると消える。**
残したいファイルは `with` の中で移動しておく。

```python
from comken.core.files import move_file

with Kintai() as kintai:
    kintai.to(HomePage).export_csv()
    files = kintai.downloads.wait()                     # .crdownload が消えるまで待つ
    move_file(files[0], r"C:\作業\output")       # with の中で移動する
```

- `wait()` は前回のファイルが残っていても誤検出しない（新しく増えた分だけを返す）
- 時間内に終わらなければ `BrowserError` になる

---

### Page / SitePage（画面クラス）

画面ごとに `Page`（サイト共通の処理があれば `SitePage`）を継承したクラスを作る。
セレクターは `Locator` のクラス変数としてクラスの先頭にまとめる。

```python
from comken.toolbox.browser import Locator, SitePage

class LoginPage(SitePage):
    BASE_URL = "https://example.com"

    USERNAME = Locator.id("username")
    PASSWORD = Locator.id("password")
    LOGIN_BTN = Locator.css("#login-btn")

    def login(self, username: str, password: str) -> "DashboardPage":
        from .dashboard_page import DashboardPage

        self.go("/login")
        self.input(self.USERNAME, username)
        self.input(self.PASSWORD, password)
        self.click(self.LOGIN_BTN)
        return self.to(DashboardPage)           # 遷移先の画面クラスを返す
```

**メソッドの探し方**: 正確な名前・シグネチャは
`python tools/export_for_chat.py` が作る API.md の `Page` を参照する
（実装から生成されるため、食い違わない）。
ここでは用途別の見取り図だけ示す。

| したいこと | 系統 |
|---|---|
| クリック・入力・プルダウン選択・スクロール・ドラッグ＆ドロップ | 操作系（`click` / `input` / `select_*` / `scroll_*` / `drag_drop`） |
| ボタンがあればクリック、無ければ何もしない | `click_if_present`（ボタンが既に消えていることがある画面向け） |
| テキスト・属性を読む、存在確認・件数（待たない） | 読み取り系（`read_*` / `has_element` / `count_elements`） |
| 要素があり、かつ表示文字も空でなければ例外を送出する | `raise_if_shown`（ログイン失敗・パスワード拒否など） |
| 表示・非表示を待つ | 待機系（`wait_visible` / `wait_invisible`） |
| フォーム送信後、URL が変わるかエラーが出るまで待つ | `wait_for_result`（結果が非同期で少し遅れて出る画面向け。よくある2択専用の短縮形） |
| 条件を自分で組み合わせて、どれか一つが最初に真になるまで待つ | `wait_until_any`（`url_changed` / `text_shown` 等の条件と組み合わせる） |
| with に入った時点の URL を基準に、抜けた後に変わるのを待つ | `wait_for_url_change()`（操作前の URL を変数に取らなくてよい） |
| 確認ダイアログの操作 | `alert_*`（`alert_accept` / `alert_dismiss` / `read_alert_text`） |
| iframe の中を操作、スクリーンショット、最終手段 | `frame()` / `save_screenshot()` / `find_element*` / `execute_script()` |

要素は自動で待機する（既定10秒）。時間内に見つからない場合は `ElementNotFoundError` になり、
**どのセレクターで失敗したか**がメッセージに出る。`time.sleep` で待たないこと。

セレクターは `Locator.id` > `Locator.name` > `Locator.css` > `Locator.xpath` の順で選ぶ。
値は Edge の開発者ツール（F12）で確認する。絶対 XPath は使わない。

複数一致する場合の優先順位:

1. **セレクター側で一意に絞り込む（原則）** — 例: `Locator.css("table tr:nth-child(2) .edit-btn")`
2. リストで取得して選ぶ — `read_texts(LOC)` / `count_elements(LOC)`
3. 何番目かを直接指定（最終手段） — `click(LOC, index=1)`（0始まり）

---

### サンプル実装

`comken/toolbox/browser/sites/cms/` にサイト実装の見本がある
（実行スクリプトの例は examples/README.md 参照）。

**上の「1サイト＝1フォルダ」で書いてある**ので、形の見本としてそのまま真似できる。

```
comken/toolbox/browser/sites/cms/
├── site.py                 # サイトクラス＋このサイトの BrowserOptions
└── pages/
    ├── app_page.py         # このサイトの画面に共通
    ├── login_page.py       # ログイン画面
    └── top_page.py         # ログイン後の画面
```

プロジェクト側でサイトを増やすときは `sites/<サイト名>/` をもう1つ作るだけで、
既にあるサイトのファイルには触らない。

実行スクリプトの例は `examples/README.md` を参照（Edge + msedgedriver が必要）。

---

## 関連

- 公開 API — 型ヒント付き署名・引数・戻り値・例外（`python tools\export_for_chat.py` で生成）
- [エラー対応ガイド](../ERRORS.md#ブラウザedge-自動操作のエラー) — エラー名から対処を引く
- `comken/toolbox/browser/sites/cms/` — サイト実装の見本
