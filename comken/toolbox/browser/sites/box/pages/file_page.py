"""comken/toolbox/browser/sites/box/pages/file_page.py — Box のファイル詳細画面。

``/file/{id}`` の画面。ダウンロードボタンからファイルをダウンロードし、
保存先のパスを返す。
"""

from __future__ import annotations

import logging
from pathlib import Path

from comken.exceptions import BrowserError
from comken.toolbox.browser import Locator
from comken.toolbox.browser.sites.box.pages.app_page import AppPage

logger = logging.getLogger(__name__)


def _download_not_finished_error() -> BrowserError:
    """``BrowserError`` の「ダウンロードが完了したファイルが無い」文言。"""
    return BrowserError(
        "ダウンロードが完了したファイルが見つかりません。\n"
        "次を確認してください:\n"
        "  1. ダウンロードが実際に始まっているか（画面のエラー表示）\n"
        "  2. ブラウザの保存先がこのセッションのダウンロードフォルダか\n"
        "\n対処: もう一度実行してください。"
    )


class FilePage(AppPage):
    """Box のファイル詳細画面（/file/{id}）。"""

    PATH = "/file"

    # ── セレクター ──
    # ファイルのダウンロードボタン。
    # ``data-testid="download-button"`` と ``data-resin-target="bulkdownload"`` は、
    # 後ろにあるフォルダ画面の一括ダウンロードなので使わない
    # 根拠: 公開フォルダのファイル画面の実際の HTML（2026-12-16）。ログイン後の画面では未確認
    DOWNLOAD_BTN = Locator.css("button[data-resin-target='download']")

    def download(self) -> Path:
        """ファイルをダウンロードし、保存されたファイルのパスを返す。

        ダウンロードの完了待ちはセッションの ``download_dir.wait()`` で行う
        （``.crdownload`` が消えるまで待つ）。

        Returns:
            ダウンロード先（セッションのダウンロードフォルダ）に保存されたパス。

        Raises:
            BrowserError: ダウンロードが終わる前に時間切れになった場合。
            ElementNotFoundError: ダウンロードボタンが見つからない場合。
        """
        self.click(self.DOWNLOAD_BTN)
        files = self.session.download_dir.wait()
        if not files:
            raise _download_not_finished_error()
        logger.info("ダウンロードが完了しました: 件数=%d", len(files))
        return files[0]
