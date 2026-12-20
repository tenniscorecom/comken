"""comken/toolbox/browser/management/tabs.py — タブを開閉する内部管理。

1つのブラウザーセッション内でのみ使う。
"""

import logging
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.support.ui import WebDriverWait

from comken.core.timer import measure
from comken.exceptions import BrowserError
from comken.toolbox.browser.locator import Locator

logger = logging.getLogger(__name__)


def _popup_tab_not_opened_error(seconds: int) -> BrowserError:
    """``BrowserError`` の「別タブが開かない」文言。

    発生箇所: BrowserSession.popup_tab()
    """
    return BrowserError(
        f"新しいタブが {seconds} 秒以内に開きませんでした。\n"
        "次を確認してください:\n"
        "  1. popup_tab() に入る前に、タブを開く操作（リンクのクリック等）を済ませているか\n"
        "  2. ポップアップがブラウザにブロックされていないか"
        "（BrowserOptions.DISABLE_POPUP_BLOCKING を True にする）\n"
        "  3. 実際は同じタブで開いていないか（その場合 popup_tab は不要）"
        "\n対処: もう一度実行してください。続く場合は、その画面の「別ウィンドウで開く」ボタンが"
        "変わった可能性があるので管理者へ連絡してください。"
    )


# ``load_many`` が、読み込み中のタブを確かめ直す間隔（秒）。
TAB_POLL_INTERVAL_SECONDS = 0.5
# バックグラウンドで開いたタブが window_handles に現れるのを待つ上限（秒）。
# 開かなかった URL は ``_open_in_background`` が None を返して 1 件だけ飛ばす。
NEW_TAB_TIMEOUT_SECONDS = 10


class TabManager:
    """1つの WebDriver のタブを開閉し、元のタブへ確実に戻す。"""

    def __init__(self, driver: webdriver.Edge, session_name: str) -> None:
        """タブ操作に使う WebDriver と、ログに出すセッション名を持つ。"""
        self._driver = driver
        self._session_name = session_name

    @contextmanager
    def popup(self, seconds: int) -> Iterator[None]:
        """新しく開いたタブへ移動し、終了時に閉じて元のタブへ戻る。"""
        original = self._driver.current_window_handle
        # 新しいタブが現れるまで待つ。ここで待たないと、元のタブの画面を
        # 別タブとして操作してしまう。
        self._wait_for_new_tab(original, seconds)
        # 元のタブ以外で最後に見つかったタブを「新しく開いたタブ」とみなす。
        opened = [handle for handle in self._driver.window_handles if handle != original][-1]
        self._driver.switch_to.window(opened)
        try:
            yield
        finally:
            # 中で例外が出ても、閉じて元のタブへ戻す（戻さないと次の操作が
            # 別タブに対して行われる）。
            self._close_popup(opened, original)

    def load_many(
        self, urls: Sequence[str], ready: Locator | None, max_open: int, seconds: int
    ) -> Iterator[str]:
        """URLを複数タブで先に開き、読み込みが終わった順にURLを返す。"""
        original = self._driver.current_window_handle
        # まだ開いていない URL と、開いているタブを分けて持つ。
        # ``opened`` の値は「URL」と「タブを開いた時刻」で、後者は待ち時間の判定に使う。
        waiting = list(urls)
        opened: dict[str, tuple[str, float]] = {}
        try:
            while waiting or opened:
                # 同時に開いておく枚数が上限に達していなければ、URL を順に開く。
                # 1 枚ずつ待って開くのではなく先にまとめて開くことで、
                # 読み込みの待ち時間をブラウザ側で重ねられる。
                while waiting and len(opened) < max_open:
                    url = waiting.pop(0)
                    handle = self._open_in_background(url)
                    if handle is not None:
                        opened[handle] = (url, time.monotonic())
                # 読み込みが終わったタブを 1 つ取り出す。取り出せなかったときは
                # 少し待って状態を確かめ直す。
                finished = self._take_finished(opened, ready, seconds)
                if finished is None:
                    time.sleep(TAB_POLL_INTERVAL_SECONDS)
                    continue
                handle, url = finished
                # 取り出したタブへ移ってから yield する。呼び出し側は
                # このタブの画面をそのまま操作できる。
                self._driver.switch_to.window(handle)
                try:
                    yield url
                finally:
                    # 処理が終わったらこのタブは用済みなので、管理表から外して閉じる。
                    del opened[handle]
                    self._close(handle)
        finally:
            # 途中で例外が出ても、開いたままのタブを全部閉じて元のタブへ戻す。
            for handle in list(opened):
                self._close(handle)
            if original in self._driver.window_handles:
                self._driver.switch_to.window(original)

    @measure
    def _open_in_background(self, url: str) -> str | None:
        """URL を別タブで開く。開かなかった場合は None を返す。"""
        # 開く前のタブ一覧を覚えておく。開いた後に増えたタブが、新しいタブになる。
        before = set(self._driver.window_handles)
        # 現在のタブは動かさず別タブで開く。読み込み待ちの間も元の画面を
        # 失わないため。
        self._driver.execute_script("window.open(arguments[0], '_blank');", url)
        try:
            # タブが window_handles に増えるまで待つ。
            WebDriverWait(self._driver, NEW_TAB_TIMEOUT_SECONDS).until(
                lambda driver: set(driver.window_handles) - before
            )
        except TimeoutException:
            # 1 枚開けなくても残りの URL は処理したいので、この URL だけを
            # 飛ばして続ける。区別できるよう None を返す。
            logger.warning("タブを開けませんでした（この URL は飛ばします）: %s", url)
            return None
        return next(iter(set(self._driver.window_handles) - before))

    def _take_finished(
        self, opened: dict[str, tuple[str, float]], ready: Locator | None, seconds: int
    ) -> tuple[str, str] | None:
        """読み込みが終わったタブを 1 つ取り出す。終わって無いなら None。

        ``opened`` は「取り出した・諦めた」タブをこの関数で外す。
        """
        # 途中で ``opened`` を書き換えるため、コピーを回している。
        for handle, (url, started_at) in list(opened.items()):
            # ページ側がタブを閉じた場合。開いたままの扱いにすると、
            # 存在しないタブを操作してエラーになる。
            if handle not in self._driver.window_handles:
                logger.warning("読み込み中にタブが閉じられました: %s", url)
                del opened[handle]
                continue
            # 読み込み完了の判定。``ready`` が無ければ HTML の読み込み完了を見る。
            if self._is_loaded(handle, ready):
                return handle, url
            # 待ち時間を超えたタブは諦めて閉じる。外さないと
            # 「同時に開いている枚数」の枠を使い切ったままになるため。
            if time.monotonic() - started_at > seconds:
                logger.warning("%s 秒以内に読み込めませんでした（飛ばします）: %s", seconds, url)
                del opened[handle]
                self._close(handle)
        return None

    def _is_loaded(self, handle: str, ready: Locator | None) -> bool:
        """タブが読み込み完了かを判定する。判定できなければ False。

        ``ready`` が指定されていればその要素があるか、無ければ
        HTML の ``document.readyState`` で判定する。
        """
        try:
            # 調べたいタブへ移ってから見る（要素の検索は現在のタブだけを対象にする）。
            self._driver.switch_to.window(handle)
            if ready is not None:
                # 目印の要素が現れたら「中身のある画面」とみなす。
                return bool(self._driver.find_elements(*ready))
            # 目印が無いときは HTML の読み込み完了だけを判定材料にする。
            return self._driver.execute_script("return document.readyState") == "complete"
        except Exception:
            # 確認中にタブが閉じられるなど、いろいろな例外が出うる。
            # 1 枚で失敗しても全体を止めないよう「未完了」として扱い、次のタブを見る。
            logger.warning("タブの状態を確認できませんでした", exc_info=True)
            return False

    def _close(self, handle: str) -> None:
        """タブを閉じる。既に無ければ何もしない。"""
        try:
            # 既に閉じられている（ページ側が閉じた）場合は何もしない。
            if handle in self._driver.window_handles:
                # ``close()`` は現在のタブを閉じるので、閉じる前にそのタブへ移す。
                self._driver.switch_to.window(handle)
                self._driver.close()
        except Exception:
            # 閉じられなくても処理は続ける。タブが残るのは害にならないが、
            # 失敗はログに残す（後で原因を追えるように）。
            logger.warning("タブを閉じられませんでした", exc_info=True)

    def _close_popup(self, opened: str, original: str) -> None:
        """開いた別タブを閉じ、元のタブへ戻す。"""
        try:
            # 別タブを閉じる（既に閉じられている場合は何もしない）。
            if opened in self._driver.window_handles:
                self._driver.close()
            # 元のタブへ戻す。ここを忘れると、以降の操作が別タブに対して行われる。
            if original in self._driver.window_handles:
                self._driver.switch_to.window(original)
            else:
                # 元のタブが消えていたら戻れないので警告だけ残す。
                # ここで例外を投げると、with の中で起きた例外を隠してしまうため。
                logger.warning(
                    "元のタブが閉じられていたため、戻れませんでした: %s",
                    self._session_name,
                )
        except Exception:
            logger.warning("別タブの後始末に失敗しました: %s", self._session_name, exc_info=True)

    @measure
    def _wait_for_new_tab(self, original: str, seconds: int) -> None:
        """元以外のタブが現れるまで待つ。無ければ ``BrowserError``。"""
        try:
            # 元のタブ以外が 1 つでもあれば「別タブが開いた」とみなす。
            WebDriverWait(self._driver, seconds).until(
                lambda driver: any(handle != original for handle in driver.window_handles)
            )
        except TimeoutException as error:
            # 原因がいくつか考えられるので、番号付きの対処を添えた文言で伝える。
            raise _popup_tab_not_opened_error(seconds) from error
