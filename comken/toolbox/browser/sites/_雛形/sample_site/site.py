"""sample_site/site.py — サイトクラス（SiteBase のサブクラス）。

このファイルは「どのサイトか」だけを持つ。画面の操作は pages/ 以下の
画面クラスに書く（1サイト＝1フォルダの考え方は docs/機能/browser.md 参照）。

使う側:

    from src.sites.sample_site import SampleSite

    with SampleSite() as site:
        home = site.go_login().login()
        logger.info("1 件目: %s", home.get_first_name())
"""

# 遷移先の import は型注釈だけ TYPE_CHECKING、実行時はメソッド内に分けているのは、
# 画面クラス同士の循環importを避けるため（循環の有無に関わらず一律この形にする）
from __future__ import annotations

from typing import TYPE_CHECKING

from comken.toolbox.browser import SiteBase

if TYPE_CHECKING:
    # ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す）
    from src.sites.sample_site.pages.login_page import LoginPage


# ★書き換える: サイトクラスの名前（SampleSite を実際のサイト名に直す。例: Kintai）
class SampleSite(SiteBase):
    """サイトクラス。サイト固有の値と、最初に開く画面をここに書く。"""

    # セッション名は、ダウンロード先・ログ・ログイン状態を分ける鍵になる。
    # 英数字とアンダースコアだけを使う。
    # 名前を変えると、前のログイン状態やダウンロード先は引き継がれない。
    # ★書き換える: セッション名 NAME（英数字とアンダースコアだけ使う）
    NAME = "sample_site"

    # 画面クラスは BASE_URL からの相対パスで開くので、ここがサイトの入口になる。
    # ★書き換える: サイトの入口 URL（社内システムの実 URL に直す）
    BASE_URL = "https://example.invalid"

    # どのプロジェクト／誰が作ったサイトかを管理者が把握するために使う。
    # 空のままだとブラウザ起動時に止まる（サイト名と持ち主の記入が必須）。
    # ★書き換える: 持ち主 OWNER（プロジェクト名 / 担当者）
    OWNER = "プロジェクト名 / 担当者"

    # 起動オプションは既定のままでよければ書かなくてよい。
    # 変えたいときだけ、このファイルに BrowserOptions のサブクラスを作って
    # 「OPTIONS = 〇〇Options」を置く（書ける項目は print(BrowserOptions()) で一覧できる）。

    def go_login(self) -> LoginPage:
        """ログイン画面を開く。"""
        # ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す）
        from src.sites.sample_site.pages.login_page import LoginPage

        # ログイン画面の URL は LoginPage.PATH に1つだけ書いてある。
        # ここで "/login" と直書きすると、URL を直したつもりで片方だけ古くなる事故が起きる。
        return self.to(LoginPage).go(LoginPage.PATH)
