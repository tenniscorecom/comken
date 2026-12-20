"""comken/toolbox/browser/page/reading.py — 画面から値を読む（read_* / has_element など）。"""

from __future__ import annotations

import logging
from collections.abc import Callable

from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.support import expected_conditions as EC

from comken.toolbox.browser.locator import Locator
from comken.toolbox.browser.page.base import PageBase

logger = logging.getLogger(__name__)


class ReadingMixin(PageBase):
    """画面から値を読む（read_* / has_element / count_elements）。"""

    def read_text(self, locator: Locator) -> str:
        """要素の表示文字を返す。"""
        with self.session._operating(f"read_text({locator})"):
            text = self._until(EC.visibility_of_element_located(locator), locator, "表示され").text
            # 表示文字は業務データになり得るので値そのものは出さない
            logger.debug("テキストを読みました: locator=%s length=%d", locator, len(text))
            return text

    def read_text_if_shown(self, locator: Locator) -> str:
        """表示されていれば表示文字を返す。表示されていない・要素が無ければ空文字。

        **待たない**（その場で確認する）。``read_text`` は「表示されるまで待つ」ので、
        エラー枠が**常に HTML にあるが非表示**の画面では、待つ間ずっと出ない枠なので
        タイムアウトして止まる。このメソッドはそういう画面向けの「見ているだけ」の
        読み取り。

        Args:
            locator: 対象のセレクター。

        Returns:
            表示文字。表示されていない・要素が無い・文字が空なら ``""``。
        """
        with self.session._operating(f"read_text_if_shown({locator})"):
            for element in self.session.raw.find_elements(*locator):
                # Selenium の .text は非表示の要素だと空文字を返す。
                # そのため「表示文字が空でない要素」がそのまま表示されている要素の
                # 代わりになる（is_displayed() を個別に聞く必要が無い）。
                text = element.text
                if text:
                    # 表示文字は業務データになり得るので値そのものは出さない
                    logger.debug("テキストを読みました: locator=%s length=%d", locator, len(text))
                    return text
            logger.debug("表示されているテキストはありませんでした: locator=%s", locator)
            return ""

    def read_texts(self, locator: Locator) -> list[str]:
        """一致する全要素の表示文字をリストで返す（一覧表の全行を読むときなど）。"""
        with self.session._operating(f"read_texts({locator})"):
            elements = self._until(
                EC.presence_of_all_elements_located(locator), locator, "見つかり"
            )
            texts = [element.text for element in elements]
            # 全要素の長さの合計だけ出し、値そのものは出さない
            logger.debug(
                "テキスト一覧を読みました: locator=%s 件数=%d 合計文字数=%d",
                locator,
                len(texts),
                sum(len(t) for t in texts),
            )
            return texts

    def read_attribute(self, locator: Locator, name: str) -> str | None:
        """要素の属性値を返す（href やチェック状態など）。属性が無ければ None。

        Args:
            locator: 対象のセレクター。
            name: 属性名（例: "href", "value", "checked"）。
        """
        with self.session._operating(f"read_attribute({locator}, {name})"):
            element = self._until(EC.presence_of_element_located(locator), locator, "見つかり")
            value = element.get_attribute(name)
            # 値そのものは出さない（href や value 属性は業務データの可能性）
            logger.debug(
                "属性を読みました: locator=%s name=%s 取得=%s",
                locator,
                name,
                "あり" if value is not None else "なし",
            )
            return value

    def has_element(self, locator: Locator) -> bool:
        """要素が HTML 上に在るかを返す（待たずにその場で確認する）。

        「在れば押す」のような分岐に使う。表示されているかどうかは見ない。
        """
        with self.session._operating(f"has_element({locator})"):
            try:
                self.session.raw.find_element(*locator)
                logger.debug("要素の存在を検出しました: locator=%s 結果=あり", locator)
                return True
            except NoSuchElementException:
                logger.debug("要素の存在を検出しました: locator=%s 結果=なし", locator)
                return False

    def raise_if_shown(self, locator: Locator, make_error: Callable[[str], Exception]) -> None:
        """locator の要素が画面に出ていれば、表示文字を渡して作った例外を送出する。

        ログイン失敗・パスワード変更の拒否など、「エラー表示の有無で成否を
        判定する」画面で共通して使う。表示されていなければ何もしない。
        要素はあっても表示文字が空（コンテナだけ先に描画され、文字は後から
        入る等）の場合も、まだ「出ていない」扱いにして何もしない。

            self.raise_if_shown(self.ERROR_MSG, LoginFailedError)

        make_error には、表示文字（str）を1つだけ受け取る例外クラス・関数を渡す
        （``LoginFailedError`` / ``PasswordRejectedError`` はどちらも
        ``__init__(self, reason: str)`` なので、クラスをそのまま渡せる）。
        """
        with self.session._operating(f"raise_if_shown({locator})"):
            # 待つ読み取り（read_text）にすると、「HTML にあるが非表示」のエラー枠で
            # 表示待ちのタイムアウトが起きて止まるため、待たない読み取りを使う。
            text = self.read_text_if_shown(locator)
            if text:
                raise make_error(text)

    def count_elements(self, locator: Locator) -> int:
        """一致する要素の数を返す（待たずにその場で数える。無ければ 0）。"""
        with self.session._operating(f"count_elements({locator})"):
            count = len(self.session.raw.find_elements(*locator))
            logger.debug("要素を数えました: locator=%s 件数=%d", locator, count)
            return count
