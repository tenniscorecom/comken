"""sample_site/pages/sample_page.py — このサイトの画面に共通する基底クラス。

login_page.py / home_page.py はこのクラスを継承する。
ここに書くのは「どの画面でも同じもの」だけ。画面ごとのセレクターは
各画面クラスへ置く（画面の HTML が変わったとき直す場所が散らばらないように）。

``BASE_URL`` はここでは書かない。``SitePage.BASE_URL`` が未設定のときは、
起動したサイトクラス（``SampleSite``）の ``BASE_URL`` へ自動でフォールバックする
（解決順は ``comken/toolbox/browser/page/site.py`` を参照）。同じ値を
``site.py`` とここの2箇所に書くと、書き換え忘れで食い違う事故につながる。
"""

from comken.toolbox.browser import Locator, SitePage


class SamplePage(SitePage):
    """このサイトの画面共通。全画面クラスはこのクラスを継承する。"""

    # ★書き換える: エラー表示のセレクター（サイト全体で共通する表示。実際の画面に合わせて直す）
    # ログイン失敗でも検索失敗でも同じ場所に出る表示にしておくと、
    # 画面ごとに別のセレクターを書き足さずに済む。
    ERROR_MESSAGE = Locator.css(".error-message")

    def get_error_message(self) -> str:
        """画面上部のエラー表示の文言を返す。"""
        return self.read_text(self.ERROR_MESSAGE)
