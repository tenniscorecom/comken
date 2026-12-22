"""sample_site/pages/home_page.py — ログイン後の画面。

この画面の代表的な操作を2つ置いてある（一覧から1件読む・ダウンロードする）。
このサイトで行う業務処理は、画面の操作をここに足していく。
"""

from pathlib import Path

from comken.toolbox.browser import Locator

# ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す）
from src.sites.sample_site.pages.sample_page import SamplePage


class HomePage(SamplePage):
    """ログイン後の画面。"""

    # ★書き換える: 一覧表とダウンロードボタンのセレクター（実際の画面に合わせて直す）
    # セレクターはクラスの先頭にまとめる。画面の HTML が変わったとき、
    # 直す場所がクラスの先頭に集まったままになる。
    # 一覧の氏名を全部読むときは read_texts(self.LIST_NAMES) を使う。
    LIST_NAMES = Locator.css("table.list tbody tr .name")
    FIRST_ROW_NAME = Locator.css("table.list tbody tr:first-child .name")
    DOWNLOAD_BTN = Locator.css("button.download")

    def get_first_name(self) -> str:
        """一覧の1件目の名前を読み取る。

        要素が見つからないままでは値を返せないため、read_text() は
        規定時間まで待って、見つからなければ ElementNotFoundError になる
        （空文字を返して黙って進むことはしない）。
        """
        return self.read_text(self.FIRST_ROW_NAME)

    def download_report(self) -> Path:
        """レポートをダウンロードし、完了したファイルのパスを返す。

        ブラウザはダウンロードの完了を待たずに次の操作へ進むため、
        そのままでは「ファイルが無い」状態になることがある。
        ``download_dir.wait()`` は書きかけの拡張子（.crdownload）が消えるまで
        待つので、これを呼んでからファイルのパスを取る。
        """
        self.click(self.DOWNLOAD_BTN)
        files = self.session.download_dir.wait()
        # wait() は完了したファイルが1件以上あるときしか戻らないので、先頭で問題ない
        return files[0]
