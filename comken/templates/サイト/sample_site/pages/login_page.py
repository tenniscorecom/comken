"""sample_site/pages/login_page.py — ログイン画面。

ID とパスワードを入力してログインし、ログイン後の画面（HomePage）を返す。
パスワードはコードに書かず、認証情報（Credentials）から読み込む。
"""

# 遷移先の HomePage は型注釈にだけ使うので TYPE_CHECKING の中に置き、
# 実行時にはメソッドの中で import する（画面クラス同士の循環importを避けるため）
from __future__ import annotations

from typing import TYPE_CHECKING

from comken.exceptions import LoginFailedError
from comken.toolbox.browser import Locator
from comken.toolbox.credentials import Credentials

# ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す）
from src.sites.sample_site.pages.sample_page import SamplePage

if TYPE_CHECKING:
    # IDE の補完・型チェック用。ランタイムでは import されない
    from src.sites.sample_site.pages.home_page import HomePage


class LoginPage(SamplePage):
    """ログイン画面。"""

    # ★書き換える: ログイン画面の URL（サイトごとのパスに直す）
    # サイトの入口（go_login()）と、ここには1か所だけ書く。
    PATH = "/login"

    # ★書き換える: 入力欄とログインボタンのセレクター（実際の画面に合わせて直す）
    # セレクターの優先順位は id → name → css の順（docs/機能/browser.md 参照）。
    # ブラウザの F12 で HTML を確認して、実際の要素に合わせて直す。
    USERNAME = Locator.id("username")
    PASSWORD = Locator.id("password")
    LOGIN_BTN = Locator.css("button[type=submit]")

    # ★書き換える: 認証情報のサイト名（python -m comken cred gui で登録した名前にする）
    # この名前配下に username / password の2項目を登録しておくと、
    # 下の login() が自動で読みに行く。値はコードに書かない。
    CREDENTIAL_SITE = "sample_site"

    def login(self) -> HomePage:
        """認証情報を読み、ログインして HomePage を返す。

        画面遷移メソッドは遷移先のページクラスを返す。呼び出し側は
        返ってきたオブジェクトをそのまま使える:

            home = site.go_login().login()
            logger.info("1 件目: %s", home.get_first_name())

        ユーザー名・パスワードが間違っている場合はログイン画面にエラー表示が
        残るため、``LoginFailedError``（サイト側のエラー文言つき）を送出する。
        呼び出し側で個別に判定を書く必要はない。

        サイトによっては、パスワード欄への入力完了などをきっかけに非同期で
        ログインが進み、ログインボタンが押せる状態のまま消えている（既に
        ログイン済み）ことがある。押せないボタンを待って ElementNotFoundError
        になるのを避けるため、``click_if_present()`` でボタンの有無を確かめて
        から押す（無ければクリックせずそのまま画面判定へ進む）。
        """
        # ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す）
        from src.sites.sample_site.pages.home_page import HomePage

        # 認証情報はこの1か所から読む。サイト名を変えたときは
        # CREDENTIAL_SITE を直す（登録し直す名前も変わっているはず）。
        cred = Credentials(self.CREDENTIAL_SITE)

        # ログイン前の URL。ログインが成功すると URL が変わるため、
        # 「結果が出たか」の判定に使う。
        url_before_login = self.session.current_url

        self.input(self.USERNAME, cred.username)
        self.input(self.PASSWORD, cred.password)
        # 要素が無ければ click_if_present() 自身が info ログを残す
        self.click_if_present(self.LOGIN_BTN)

        # 「URL が変わる（成功）」か「エラー表示が出る（失敗）」の
        # どちらかが先に起きた時点で結果が確定する。
        # クリック直後に一度だけ確かめる書き方だと、非同期で遅れて出る
        # エラー表示を読み飛ばして、失敗なのに成功と判定してしまう。
        self.wait_for_result(url_before_login, self.ERROR_MESSAGE)
        self.raise_if_shown(self.ERROR_MESSAGE, LoginFailedError)
        return self.to(HomePage)
