"""Box サイト（comken/toolbox/browser/sites/box/）のテスト。

実ブラウザは起動せず、tests/test_browser_sites_ams.py と同じく WebDriver を
モックする。確かめるのは判断の部分（リンクの href の読み取り・名前の探索・
作成・アップロード・ログインの分岐）だけ。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.common.by import By

from comken.exceptions import BrowserError, LoginFailedError
from comken.toolbox.browser import BrowserOptions, DownloadDir, Locator
from comken.toolbox.browser.management.sessions import BrowserSession
from comken.toolbox.browser.sites.box.pages import folder_page as folder_page_module
from comken.toolbox.browser.sites.box.pages.app_page import AppPage
from comken.toolbox.browser.sites.box.pages.folder_page import BoxItem, FolderPage
from comken.toolbox.browser.sites.box.pages.login_page import LoginPage
from comken.toolbox.browser.sites.box.site import Box, BoxBrowserOptions


def _key(locator: Locator) -> tuple[str, str]:
    """セレクターを「(by, value)」の組にする（要素表のキーにするため）。"""
    return (locator.by, locator.value)


class _InstantWait:
    """待たない WebDriverWait の代用。条件は 1 回だけ評価する。

    本物の WebDriverWait は条件が満たされるまで待つため、素の WebDriver を
    モックしたテストでは要素が見つからずにタイムアウトする。ここでは条件を
    1 回だけ評価し、満たさなかったらすぐ TimeoutException にして、
    本物と同じ ``ElementNotFoundError`` として扱えるようにする。
    """

    def __init__(self, driver: Any) -> None:
        self._driver = driver

    def until(self, condition: Callable[[Any], Any], message: str = "") -> Any:
        try:
            value = condition(self._driver)
        except NoSuchElementException as error:
            raise TimeoutException(message) from error
        if not value:
            raise TimeoutException(message)
        return value


def _xpath_literals(value: str) -> list[str]:
    """XPath に含まれる引用符つきの文字列（``'...'``）を抜き出す。"""
    return re.findall(r"'([^']*)'", value)


def _matches_locator(locator: Locator, element: Any) -> bool:
    """要素がセレクターに一致するかを判定する（XPath の表示文字列だけ）。

    XPath で表示文字列を探す場合、「セレクターに書かれた文言」を要素の表示
    文字が含んでいるときだけ一致する。**文言が変わると見つからなくなる**ことを
    確かめるため（表示文字列で探すボタンのテストで使う）。

    表示文字を持たない要素（モックの属性だけを持つ要素）は判定の対象にしない
    （既存のテストを壊さないため）。
    """
    if locator.by != By.XPATH:
        return True
    text = getattr(element, "text", None)
    if not isinstance(text, str):
        return True
    literals = _xpath_literals(locator.value)
    if not literals:
        return True
    return any(literal in text for literal in literals)


def _matching(
    elements: dict[tuple[str, str], list[Any]],
    locator: Locator,
) -> list[Any]:
    """セレクターに一致する要素のリストを返す。"""
    return [
        element
        for element in elements.get((locator.by, locator.value), [])
        if _matches_locator(locator, element)
    ]


def _make_driver(elements: dict[tuple[str, str], list[Any]]) -> MagicMock:
    """要素探索だけ本物の Selenium と同じ挙動にする WebDriver の代用。

    ``elements`` は「(by, value) → 要素のリスト」の対応表。テストの途中で
    書き換えると、探索結果も入れ替わる（ログインの2段目のように、
    操作の結果で要素が出現する場面で使う）。
    """
    driver = MagicMock()

    def find_element(by: str, value: str) -> Any:
        found = _matching(elements, Locator(by, value))
        if not found:
            raise NoSuchElementException()
        return found[0]

    def find_elements(by: str, value: str) -> list[Any]:
        return _matching(elements, Locator(by, value))

    driver.find_element.side_effect = find_element
    driver.find_elements.side_effect = find_elements
    driver.execute_script.return_value = False  # スクロールしても動かない（1 画面に収まる一覧）
    driver.current_url = "https://app.box.com/login"
    return driver


class _FakeClock:
    """待ち時間を進ませる時計の代用（``time`` モジュールの代わりに使う）。

    ``sleep()`` を呼んだ回数を数え、``on_sleep`` で「待っている間に起きること」
    を再現する（Box のログイン完了など）。
    """

    def __init__(self, on_sleep: Callable[[], None] | None = None) -> None:
        self.now = 0.0
        self.sleep_count = 0
        self._on_sleep = on_sleep

    def monotonic(self) -> float:
        """経過時間（秒）を返す。"""
        return self.now

    def sleep(self, seconds: float) -> None:
        """待つ。呼ぶたびに時計を進め、``on_sleep`` を呼ぶ。"""
        self.sleep_count += 1
        self.now += seconds
        if self._on_sleep is not None:
            self._on_sleep()


def _mock_element() -> MagicMock:
    """要素の代用。表示・操作可能の判定が真になるようにする。

    selenium の ``_element_if_visible()`` は ``element.is_displayed() == True``
    と比べるので、判定結果が真の Python の ``True`` を返さないと
    「表示されていない要素」と判定されてしまう。
    """
    element = MagicMock()
    element.is_displayed.return_value = True
    element.is_enabled.return_value = True
    return element


def _element(text: str = "", href: str | None = None) -> MagicMock:
    """要素の代用。表示文字と href を持つ。"""
    element = _mock_element()
    element.text = text
    element.get_attribute.return_value = href
    return element


def _row(*links: MagicMock) -> MagicMock:
    """一覧の1行の代用。行の中のリンクを返す。"""
    row = MagicMock()
    row.find_elements.return_value = list(links)
    return row


def _make_session(tmp_path: Path, driver: MagicMock) -> BrowserSession:
    """モックした WebDriver を持つセッションを作る。"""
    session = BrowserSession(
        name="test",
        options=BrowserOptions(),
        download_dir=DownloadDir(path=tmp_path / "dl"),
        profile_dir=None,
    )
    session._driver = driver
    session._site = Box()
    return session


def _make_folder_page(
    tmp_path: Path,
    elements: dict[tuple[str, str], list[Any]],
) -> tuple[FolderPage, MagicMock]:
    """フォルダ画面と WebDriver の代用を作る。"""
    driver = _make_driver(elements)
    session = _make_session(tmp_path, driver)
    page = FolderPage(session)
    page._wait = _InstantWait(driver)
    return page, driver


def _looked_up(driver: MagicMock) -> list[tuple[str, str]]:
    """探索されたセレクターの一覧（クリックも探索なので含まれる）。"""
    return [call.args for call in driver.find_element.call_args_list]


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """待ち時間を 0 にして、テストが長くならないようにする。"""
    monkeypatch.setattr(
        "comken.toolbox.browser.sites.box.pages.folder_page._POLL_INTERVAL_SECONDS",
        0,
    )
    monkeypatch.setattr(folder_page_module, "_LIST_LOAD_TIMEOUT_SECONDS", 0)


@pytest.fixture(autouse=True)
def hovered(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """マウスを乗せた要素の記録（ActionChains は本物の WebElement しか受け付けないため）。"""
    result: list[Any] = []

    class _Actions:
        def __init__(self, driver: Any) -> None:
            pass

        def move_to_element(self, element: Any) -> _Actions:
            result.append(element)
            return self

        def perform(self) -> None:
            pass

    monkeypatch.setattr(folder_page_module, "ActionChains", _Actions)
    return result


class TestItemReading:
    """items() — 一覧からファイル／フォルダを読み取る。"""

    def test_reads_id_and_kind_from_href(self, tmp_path):
        """ファイルとフォルダのリンクから ID と種類を取り出す。"""
        file_link = _element("報告書.txt", "/file/123")
        folder_link = _element("2026年", "/folder/456")
        elements = {_key(FolderPage.ROWS): [_row(file_link), _row(folder_link)]}
        page, _ = _make_folder_page(tmp_path, elements)

        items = page.items()

        assert items == [
            BoxItem(id="123", name="報告書.txt", kind="file"),
            BoxItem(id="456", name="2026年", kind="folder"),
        ]

    def test_reads_id_from_absolute_url(self, tmp_path):
        """絶対URLの href からも ID を取り出せる。"""
        file_link = _element("報告書.txt", "https://app.box.com/file/789")
        elements = {_key(FolderPage.ROWS): [_row(file_link)]}
        page, _ = _make_folder_page(tmp_path, elements)

        items = page.items()

        assert items == [BoxItem(id="789", name="報告書.txt", kind="file")]

    def test_ignores_links_that_are_not_items(self, tmp_path):
        """Box の項目では無いリンク（/help や /files/0）は無視する。"""
        file_link = _element("報告書.txt", "/file/123")
        help_link = _element("ヘルプ", "/help")
        all_files_link = _element("すべてのファイル", "/files/0")
        elements = {_key(FolderPage.ROWS): [_row(file_link, help_link, all_files_link)]}
        page, _ = _make_folder_page(tmp_path, elements)

        items = page.items()

        assert items == [BoxItem(id="123", name="報告書.txt", kind="file")]

    def test_returns_empty_list_when_folder_has_no_item(self, tmp_path):
        """空のフォルダでは空リストを返す（例外にしない）。"""
        elements = {_key(FolderPage.ROWS): []}
        page, _ = _make_folder_page(tmp_path, elements)

        assert page.items() == []

    @staticmethod
    def _paged(tmp_path: Path, pages: list[list[list[Any]]]) -> tuple[FolderPage, dict[str, int]]:
        """ページ → スクロール位置 → 見えている行、の一覧を持つ画面を作る。"""
        elements: dict[tuple[str, str], list[Any]] = {}
        page, driver = _make_folder_page(tmp_path, elements)
        position = {"page": 0, "scroll": 0}
        previous_link, next_link = _mock_element(), _mock_element()

        def _draw() -> None:
            elements[_key(FolderPage.ROWS)] = pages[position["page"]][position["scroll"]]
            elements[_key(FolderPage.PREVIOUS_PAGE_LINK)] = (
                [previous_link] if position["page"] > 0 else []
            )
            elements[_key(FolderPage.NEXT_PAGE_LINK)] = (
                [next_link] if position["page"] < len(pages) - 1 else []
            )
            driver.current_url = f"https://app.box.com/folder/0?page={position['page'] + 1}"

        def _turn(step: int) -> None:
            position.update(page=position["page"] + step, scroll=0)
            _draw()

        def _on_script(script: str, *args: Any) -> bool:
            before = position["scroll"]
            if script == folder_page_module._SCROLL_LIST_TOP_SCRIPT:
                position["scroll"] = 0
            else:
                position["scroll"] = min(before + 1, len(pages[position["page"]]) - 1)
            _draw()
            return position["scroll"] > before

        previous_link.click.side_effect = lambda: _turn(-1)
        next_link.click.side_effect = lambda: _turn(1)
        driver.execute_script.side_effect = _on_script
        _draw()
        return page, position

    def test_reads_rows_removed_while_scrolling_and_next_pages(self, tmp_path):
        """スクロールで消える行も、次のページの行も、重複せずに返す。"""
        rows = [_row(_element(f"{n}.txt", f"/file/{n}")) for n in range(1, 6)]
        pages = [[rows[0:2], rows[1:3]], [rows[3:4], rows[4:5]]]
        page, _ = self._paged(tmp_path, pages)

        names = ["1.txt", "2.txt", "3.txt", "4.txt", "5.txt"]
        assert [item.name for item in page.items()] == names
        # 最後のページにいても、最初のページから読み直す
        assert [item.name for item in page.items()] == names

    def test_row_is_found_where_it_is_visible(self, tmp_path):
        """行を操作するときは、その行が見えている位置で止まる。"""
        rows = [_row(_element(f"{n}.txt", f"/file/{n}")) for n in range(1, 6)]
        page, position = self._paged(tmp_path, [[rows[0:2], rows[2:3]], [rows[3:4], rows[4:5]]])

        assert page._find_row(BoxItem(id="3", name="3.txt", kind="file")) is rows[2]
        assert position == {"page": 0, "scroll": 1}

    def test_waits_until_list_is_drawn(self, tmp_path, monkeypatch):
        """一覧が描かれる前に、空のフォルダと判断しない。"""
        monkeypatch.setattr(folder_page_module, "_LIST_LOAD_TIMEOUT_SECONDS", 30)
        elements: dict[tuple[str, str], list[Any]] = {}

        def _draw() -> None:
            if clock.sleep_count == 10:
                elements[_key(FolderPage.ROWS)] = [_row(_element("1.txt", "/file/1"))]

        clock = _FakeClock(_draw)
        monkeypatch.setattr(folder_page_module, "time", clock)
        monkeypatch.setattr(folder_page_module, "_POLL_INTERVAL_SECONDS", 0.5)
        page, _ = _make_folder_page(tmp_path, elements)

        assert [item.name for item in page.items()] == ["1.txt"]


class TestFolderPageFind:
    """find() — 名前で項目を探す。"""

    def test_finds_item_by_exact_name(self, tmp_path):
        """完全一致した項目を返す。"""
        file_link = _element("報告書.txt", "/file/123")
        other_link = _element("報告書.csv", "/file/124")
        elements = {_key(FolderPage.ROWS): [_row(file_link), _row(other_link)]}
        page, _ = _make_folder_page(tmp_path, elements)

        found = page.find("報告書.txt")

        assert found == BoxItem(id="123", name="報告書.txt", kind="file")

    def test_returns_none_when_name_is_not_found(self, tmp_path):
        """見つからない場合は None を返す（例外にしない）。"""
        file_link = _element("報告書.txt", "/file/123")
        elements = {_key(FolderPage.ROWS): [_row(file_link)]}
        page, _ = _make_folder_page(tmp_path, elements)

        assert page.find("報告書.csv") is None

    def test_does_not_match_by_partial_name(self, tmp_path):
        """前方一致では拾わない（完全一致だけ）。"""
        file_link = _element("報告書.txt", "/file/123")
        elements = {_key(FolderPage.ROWS): [_row(file_link)]}
        page, _ = _make_folder_page(tmp_path, elements)

        assert page.find("報告書") is None

    def test_raises_when_same_name_appears_twice(self, tmp_path):
        """同名の項目が複数あると、どれを指すか決められないのでエラーにする。"""
        first = _element("報告書.txt", "/file/123")
        second = _element("報告書.txt", "/file/456")
        elements = {_key(FolderPage.ROWS): [_row(first), _row(second)]}
        page, _ = _make_folder_page(tmp_path, elements)

        with pytest.raises(BrowserError, match=r"報告書\.txt"):
            page.find("報告書.txt")


class TestFolderPageCreateFolder:
    """create_folder() — フォルダを作る。"""

    def test_returns_existing_folder_without_creating(self, tmp_path):
        """同名のフォルダが既にあれば、作成操作をせずにそれを返す。"""
        folder_link = _element("2026年", "/folder/456")
        elements = {_key(FolderPage.ROWS): [_row(folder_link)]}
        page, driver = _make_folder_page(tmp_path, elements)

        result = page.create_folder("2026年")

        assert result == BoxItem(id="456", name="2026年", kind="folder")
        looked_up = _looked_up(driver)
        assert _key(FolderPage.NEW_BTN) not in looked_up
        assert _key(FolderPage.CREATE_FOLDER_BTN) not in looked_up

    def test_creates_folder_when_not_found(self, tmp_path):
        """無ければ「新規」からフォルダを作る。"""
        new_button = _mock_element()
        menu_item = _mock_element()
        name_input = _mock_element()
        create_button = _mock_element()
        elements: dict[tuple[str, str], list[Any]] = {
            _key(FolderPage.ROWS): [],
            _key(FolderPage.NEW_BTN): [new_button],
            _key(FolderPage.NEW_FOLDER_MENU_ITEM): [menu_item],
            _key(FolderPage.FOLDER_NAME_INPUT): [name_input],
            _key(FolderPage.CREATE_FOLDER_BTN): [create_button],
        }

        def _on_create() -> None:
            elements[_key(FolderPage.ROWS)] = [_row(_element("新規", "/folder/999"))]

        create_button.click.side_effect = _on_create
        page, driver = _make_folder_page(tmp_path, elements)

        result = page.create_folder("新規")

        assert result == BoxItem(id="999", name="新規", kind="folder")
        name_input.send_keys.assert_called_once_with("新規")
        looked_up = _looked_up(driver)
        assert _key(FolderPage.NEW_BTN) in looked_up
        assert _key(FolderPage.NEW_FOLDER_MENU_ITEM) in looked_up
        assert _key(FolderPage.CREATE_FOLDER_BTN) in looked_up

    def test_raises_when_file_with_same_name_exists(self, tmp_path):
        """同名のファイルが既にあれば、エラーにする（黙って返さない）。"""
        file_link = _element("報告書.txt", "/file/123")
        elements = {_key(FolderPage.ROWS): [_row(file_link)]}
        page, _ = _make_folder_page(tmp_path, elements)

        with pytest.raises(BrowserError, match=r"報告書\.txt"):
            page.create_folder("報告書.txt")


class TestFolderPageUpload:
    """upload() — ファイルをアップロードする。"""

    def test_raises_before_sending_when_file_is_missing(self, tmp_path):
        """ファイルが無いときは、入力欄へ送る前にエラーにする。"""
        elements: dict[tuple[str, str], list[Any]] = {_key(FolderPage.ROWS): []}
        page, driver = _make_folder_page(tmp_path, elements)

        with pytest.raises(BrowserError, match="見つかりません"):
            page.upload(tmp_path / "存在しない.csv")

        # 入力欄へ何も送っていない（要素の探索すらしていない）
        assert driver.find_element.call_args_list == []

    @staticmethod
    def _page(
        tmp_path: Path,
        statuses: list[str],
        existing: bool = False,
        upload_button: bool = True,
        accepts: bool = True,
    ) -> tuple[FolderPage, MagicMock, MagicMock]:
        """アップロードできる画面を作る。

        Box と同じく、メニューを押す前に送ったファイルは無視する。送ったあとは、
        一覧の状態が ``statuses`` の順に変わる（最後の状態のまま止まる）。
        """
        row = _row(_element("報告書.csv", "/file/123"))
        menu_item = _element("ファイルをアップロード")
        file_input = _mock_element()
        button = FolderPage.UPLOAD_BTN if upload_button else FolderPage.NEW_BTN
        label = "アップロード" if upload_button else "新規"
        elements: dict[tuple[str, str], list[Any]] = {
            _key(FolderPage.ROWS): [row] if existing else [],
            _key(button): [_element(label)],
            _key(FolderPage.UPLOAD_MENU_ITEM): [menu_item],
            _key(FolderPage.FILE_INPUT): [file_input],
        }
        page, driver = _make_folder_page(tmp_path, elements)
        state = {"requested": False}

        def _on_menu() -> None:
            state["requested"] = accepts

        def _on_script(script: str, *args: Any) -> Any:
            if script == folder_page_module._FILE_DIALOG_REQUESTED_SCRIPT:
                return state["requested"]
            return None

        class _UploadRow:
            @property
            def text(self) -> str:
                status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
                if status.startswith("完了"):
                    elements[_key(FolderPage.ROWS)] = [row]
                return f"報告書.csv\n{status}"

        def _on_send(path: str) -> None:
            if state["requested"]:
                elements[_key(FolderPage.UPLOAD_ROWS)] = [_UploadRow()]

        menu_item.click.side_effect = _on_menu
        driver.execute_script.side_effect = _on_script
        file_input.send_keys.side_effect = _on_send
        return page, driver, file_input

    @staticmethod
    def _source(tmp_path: Path) -> Path:
        source = tmp_path / "報告書.csv"
        source.write_text("a,b\n", encoding="utf-8")
        return source

    @pytest.mark.parametrize("upload_button", [True, False])
    def test_chooses_upload_menu_before_sending(self, tmp_path, upload_button):
        """メニューを選んでからパスを送る。「アップロード」が無ければ「新規」から開く。"""
        source = self._source(tmp_path)
        page, _, file_input = self._page(tmp_path, ["完了"], upload_button=upload_button)

        result = page.upload(source)

        file_input.send_keys.assert_called_once_with(str(source.resolve()))
        assert result == BoxItem(id="123", name="報告書.csv", kind="file")

    def test_overwrite_waits_until_box_says_completed(self, tmp_path):
        """同名が既にあっても、一覧にあるだけでは終わりとせず「完了」まで待つ。"""
        statuses = ["1.0 / 2.0 MB", "2.0 / 2.0 MB", "完了\n· バージョン2"]
        page, _, _ = self._page(tmp_path, statuses, existing=True)

        result = page.upload(self._source(tmp_path))

        assert result.id == "123"
        assert statuses == ["完了\n· バージョン2"]

    def test_clears_previous_result_before_sending(self, tmp_path):
        """前のアップロードの「完了」が残っていれば、画面を読み直してから送る。"""
        page, driver, _ = self._page(tmp_path, ["完了"], existing=True)

        page.upload(self._source(tmp_path))
        driver.refresh.assert_not_called()
        page.upload(self._source(tmp_path))

        driver.refresh.assert_called_once()

    def test_overwrite_raises_when_box_shows_error(self, tmp_path):
        """上書きが失敗したら、元のファイルが一覧にあってもエラーにする。"""
        page, _, _ = self._page(tmp_path, ["エラー: 権限がありません"], existing=True)

        with pytest.raises(BrowserError, match="権限がありません"):
            page.upload(self._source(tmp_path))

    def test_raises_when_completion_is_not_shown(self, tmp_path, monkeypatch):
        """「完了」が出ないまま時間切れになったらエラーにする。"""
        monkeypatch.setattr(folder_page_module, "_UPLOAD_TIMEOUT_SECONDS", 0)
        page, _, _ = self._page(tmp_path, ["1.0 / 2.0 MB"], existing=True)

        with pytest.raises(BrowserError, match="完了を確認できません"):
            page.upload(self._source(tmp_path))

    def test_does_not_send_when_box_is_not_ready(self, tmp_path, monkeypatch):
        """メニューを押しても Box が受け付けなければ、送らずにエラーにする。"""
        monkeypatch.setattr(folder_page_module, "_UPLOAD_READY_TIMEOUT_SECONDS", 0)
        page, _, file_input = self._page(tmp_path, ["完了"], accepts=False)

        with pytest.raises(BrowserError, match="選べる状態"):
            page.upload(self._source(tmp_path))

        file_input.send_keys.assert_not_called()

    def test_raises_when_folder_has_the_same_name(self, tmp_path):
        """同名のフォルダがあれば、送る前にエラーにする。"""
        page, driver, file_input = self._page(tmp_path, ["完了"])
        driver.find_elements.side_effect = lambda by, value: (
            [_row(_element("報告書.csv", "/folder/9"))]
            if (by, value) == _key(FolderPage.ROWS)
            else []
        )

        with pytest.raises(BrowserError, match=r"報告書\.csv"):
            page.upload(self._source(tmp_path))

        file_input.send_keys.assert_not_called()


class TestFolderPageDelete:
    """delete() — ゴミ箱へ移す。"""

    def test_opens_row_menu_then_confirms(self, tmp_path, hovered):
        """行にマウスを乗せて「…」→「ごみ箱」→確認の順に押す。"""
        row = _row(_element("古い.txt", "/file/123"))
        menu_item = _element("ごみ箱")
        confirm = _mock_element()
        elements: dict[tuple[str, str], list[Any]] = {
            _key(FolderPage.ROWS): [row],
            _key(FolderPage.DELETE_MENU_ITEM): [menu_item],
            _key(FolderPage.CONFIRM_DELETE_BTN): [confirm],
        }
        page, _ = _make_folder_page(tmp_path, elements)

        page.delete("古い.txt")

        assert hovered == [row]
        row.find_element.assert_called_once_with(*FolderPage.ROW_MORE_OPTIONS_BTN)
        menu_item.click.assert_called_once()
        confirm.click.assert_called_once()


class TestFolderPageMove:
    """move() — 項目を別のフォルダへ移す。"""

    @staticmethod
    def _dialog(
        tmp_path: Path, destination_tree: dict[str, list[str]], stuck: str = ""
    ) -> tuple[FolderPage, dict[tuple[str, str], list[Any]], list[str], MagicMock]:
        """「報告書.txt」がある一覧と、移動ダイアログを持つ画面を作る。

        ``destination_tree`` は「フォルダ名 → その中のフォルダ名」。"" が「すべてのファイル」。
        ダイアログでフォルダを押すと、パンくずと一覧がそのフォルダのものに変わる。
        ``stuck`` のフォルダは、押しても開き終わらない（パンくずと一覧が変わらない）。
        戻り値の 3 つ目は、ダイアログで押したフォルダ名の記録。
        """
        opened: list[str] = []
        move_button = _mock_element()
        elements: dict[tuple[str, str], list[Any]] = {
            _key(FolderPage.ROWS): [_row(_element("報告書.txt", "/file/123"))],
            _key(FolderPage.MOVE_COPY_MENU_ITEM): [_element("Move or Copy")],
            _key(FolderPage.MOVE_DIALOG): [_mock_element()],
            _key(FolderPage.MOVE_BTN): [move_button],
        }

        def _open(name: str, path: list[str]) -> None:
            crumbs = []
            for crumb_name in ["すべてのファイル", *path]:
                crumb = _element(crumb_name, crumb_name)  # title 属性にフォルダ名が入る
                crumbs.append(crumb)
            crumbs[0].click.side_effect = lambda: _open("", [])
            elements[_key(FolderPage.MOVE_DIALOG_BREADCRUMB)] = crumbs
            buttons = []
            for child in destination_tree.get(name, []):
                button = _element(child)
                button.click.side_effect = lambda child=child: (
                    opened.append(child),
                    None if child == stuck else _open(child, [*path, child]),
                )
                buttons.append(button)
            elements[_key(FolderPage.MOVE_DIALOG_FOLDER)] = buttons

        # ダイアログは今のフォルダ（「作業中」）を開いた状態で出る
        _open("作業中", ["作業中"])

        def _on_move() -> None:
            elements[_key(FolderPage.ROWS)] = []

        move_button.click.side_effect = _on_move
        page, _ = _make_folder_page(tmp_path, elements)
        return page, elements, opened, move_button

    def test_opens_destination_from_all_files_and_moves(self, tmp_path):
        """「すべてのファイル」から移動先を順に開いて「移動」を押し、一覧から消えるまで待つ。"""
        tree = {"": ["作業中", "2026年"], "2026年": ["11月", "12月"], "作業中": []}
        page, elements, opened, move_button = self._dialog(tmp_path, tree)

        page.move("報告書.txt", ["2026年", "12月"])

        assert opened == ["2026年", "12月"]
        move_button.click.assert_called_once()
        assert elements[_key(FolderPage.ROWS)] == []

    def test_does_not_move_when_destination_is_missing(self, tmp_path, monkeypatch):
        """移動先のフォルダがダイアログに無ければ、「移動」を押さずに止める。"""
        monkeypatch.setattr(
            "comken.toolbox.browser.sites.box.pages.folder_page._DIALOG_FOLDER_TIMEOUT_SECONDS",
            0,
        )
        tree = {"": ["2026年"], "2026年": ["11月"]}
        page, _, _, move_button = self._dialog(tmp_path, tree)

        with pytest.raises(BrowserError, match="12月"):
            page.move("報告書.txt", ["2026年", "12月"])

        move_button.click.assert_not_called()

    def test_does_not_press_move_until_destination_is_opened(self, tmp_path, monkeypatch):
        """移動先を押しても開かない（パンくずが変わらない）うちは「移動」を押さない。

        押すと 1 つ手前のフォルダへ移ってしまうため。
        """
        monkeypatch.setattr(
            "comken.toolbox.browser.sites.box.pages.folder_page._DIALOG_FOLDER_TIMEOUT_SECONDS",
            0,
        )
        page, _, opened, move_button = self._dialog(tmp_path, {"": ["2026年"]}, stuck="2026年")

        with pytest.raises(BrowserError, match="2026年"):
            page.move("報告書.txt", ["2026年"])

        assert opened == ["2026年"]
        move_button.click.assert_not_called()

    def test_raises_when_item_is_missing(self, tmp_path):
        page, _, _, move_button = self._dialog(tmp_path, {"": []})

        with pytest.raises(BrowserError, match="見つかりません"):
            page.move("無い.txt", ["2026年"])

        move_button.click.assert_not_called()

    def test_raises_when_item_stays_in_list(self, tmp_path, monkeypatch):
        """「移動」を押しても一覧から消えなければ、移せなかったとしてエラーにする。"""
        monkeypatch.setattr(
            "comken.toolbox.browser.sites.box.pages.folder_page._ITEM_APPEAR_TIMEOUT_SECONDS",
            0,
        )
        page, _, _, move_button = self._dialog(tmp_path, {"": ["2026年"], "2026年": []})
        move_button.click.side_effect = None

        with pytest.raises(BrowserError, match="消えませんでした"):
            page.move("報告書.txt", ["2026年"])


class _FakeFolder:
    """``Box.upload()`` が使うフォルダ画面の代用。開いた順と作った名前を記録する。"""

    def __init__(self, folder_id: str, log: list[str]) -> None:
        self.folder_id = folder_id
        self.log = log

    def create_folder(self, name: str) -> BoxItem:
        self.log.append(f"create:{self.folder_id}/{name}")
        return BoxItem(id=f"{self.folder_id}/{name}", name=name, kind="folder")

    def upload(self, path: Path) -> BoxItem:
        self.log.append(f"upload:{self.folder_id}/{path.name}")
        return BoxItem(id="999", name=path.name, kind="file")


class TestBoxUpload:
    """Box.upload() — フォルダ名でたどって置く。"""

    @staticmethod
    def _box(monkeypatch: pytest.MonkeyPatch) -> tuple[Box, list[str]]:
        log: list[str] = []
        box = Box()

        def _go_folder(folder_id: str = "0") -> _FakeFolder:
            log.append(f"go:{folder_id}")
            return _FakeFolder(folder_id, log)

        monkeypatch.setattr(box, "go_folder", _go_folder)
        return box, log

    def test_walks_from_all_files_creating_folders_then_uploads(self, tmp_path, monkeypatch):
        source = tmp_path / "報告.xlsx"
        source.write_bytes(b"x")
        box, log = self._box(monkeypatch)

        item = box.upload(source, ["2026年", "12月"])

        assert log == [
            "go:0",
            "create:0/2026年",
            "go:0/2026年",
            "create:0/2026年/12月",
            "go:0/2026年/12月",
            "upload:0/2026年/12月/報告.xlsx",
        ]
        assert item == BoxItem(id="999", name="報告.xlsx", kind="file")

    def test_empty_destination_uploads_to_all_files(self, tmp_path, monkeypatch):
        source = tmp_path / "報告.xlsx"
        source.write_bytes(b"x")
        box, log = self._box(monkeypatch)

        box.upload(source, [])

        assert log == ["go:0", "upload:0/報告.xlsx"]

    def test_missing_file_stops_before_creating_folders(self, tmp_path, monkeypatch):
        box, log = self._box(monkeypatch)

        with pytest.raises(BrowserError, match="見つかりません"):
            box.upload(tmp_path / "無い.xlsx", ["2026年"])

        assert log == []


class _HeadlessOptions(BoxBrowserOptions):
    """HEADLESS で起動したときの起動オプション。"""

    HEADLESS = True


class _HeadlessBox(Box):
    """HEADLESS で起動したときの挙動を確かめるためのクラス。"""

    OPTIONS = _HeadlessOptions


class TestBoxLogin:
    """Box.login() — 「サインインで続行」を押してログインする。"""

    def test_presses_continue_button_and_waits_until_logged_in(self, tmp_path, monkeypatch):
        """未ログインなら「サインインで続行」を押し、ログイン済みになるまで待つ。"""
        continue_button = _element("サインインで続行")
        elements: dict[tuple[str, str], list[Any]] = {
            _key(LoginPage.CONTINUE_BTN): [continue_button],
        }
        driver = _make_driver(elements)

        def _on_click() -> None:
            # 押した直後はログイン画面を離れるが、アプリはまだ読み込み中
            elements.pop(_key(LoginPage.CONTINUE_BTN), None)
            driver.current_url = "https://app.box.com/folder/0"

        continue_button.click.side_effect = _on_click

        def _on_sleep() -> None:
            # 待っている間にアプリの目印（アカウントアイコン）が現れる
            elements[_key(AppPage.APP_SHELL)] = [_mock_element()]

        clock = _FakeClock(_on_sleep)
        monkeypatch.setattr("comken.toolbox.browser.sites.box.site.time", clock)

        box = Box()
        box.session = _make_session(tmp_path, driver)

        box.login(timeout=60, interval=1)

        continue_button.click.assert_called_once()
        # ログイン済みになるまで待った（1回以上眠っている）
        assert clock.sleep_count >= 1

    def test_does_not_press_button_when_already_logged_in(self, tmp_path):
        """既にログイン済みなら「サインインで続行」を押さない。"""
        elements: dict[tuple[str, str], list[Any]] = {
            _key(AppPage.APP_SHELL): [_mock_element()],
        }
        driver = _make_driver(elements)
        driver.current_url = "https://app.box.com/folder/0"
        box = Box()
        box.session = _make_session(tmp_path, driver)

        box.login(timeout=1, interval=0)

        # ボタンを探すことすらしない
        assert _key(LoginPage.CONTINUE_BTN) not in _looked_up(driver)

    def test_presses_the_button_written_in_japanese(self, tmp_path):
        """「サインインで続行」と書かれたボタンが押される。"""
        other_button = _element("ログイン")
        continue_button = _element("サインインで続行")
        elements: dict[tuple[str, str], list[Any]] = {
            _key(LoginPage.CONTINUE_BTN): [other_button, continue_button],
        }
        driver = _make_driver(elements)

        def _on_click() -> None:
            elements.pop(_key(LoginPage.CONTINUE_BTN), None)
            elements[_key(AppPage.APP_SHELL)] = [_mock_element()]
            driver.current_url = "https://app.box.com/folder/0"

        continue_button.click.side_effect = _on_click
        box = Box()
        box.session = _make_session(tmp_path, driver)

        box.login(timeout=1, interval=0)

        continue_button.click.assert_called_once()
        other_button.click.assert_not_called()

    def test_raises_login_failed_when_error_is_shown(self, tmp_path):
        """ログイン画面のエラー表示が出たら LoginFailedError にする。"""
        continue_button = _element("サインインで続行")
        error_element = _element("パスワードが正しくありません")
        elements: dict[tuple[str, str], list[Any]] = {
            _key(LoginPage.CONTINUE_BTN): [continue_button],
            _key(LoginPage.ERROR_MSG): [error_element],
        }
        driver = _make_driver(elements)
        driver.current_url = "https://app.box.com/login"
        box = Box()
        box.session = _make_session(tmp_path, driver)

        with pytest.raises(LoginFailedError, match="パスワードが正しくありません"):
            box.login(timeout=1, interval=0)

    def test_raises_in_headless_when_login_is_not_finished(self, tmp_path):
        """HEADLESS でログインが済む前は、待たずにエラーにする。"""
        continue_button = _element("サインインで続行")
        elements: dict[tuple[str, str], list[Any]] = {
            _key(LoginPage.CONTINUE_BTN): [continue_button],
        }
        driver = _make_driver(elements)
        box = _HeadlessBox()
        box.session = _make_session(tmp_path, driver)

        with pytest.raises(BrowserError, match="HEADLESS"):
            box.login(timeout=1, interval=0)


class TestBoxIsLoggedIn:
    """Box._is_logged_in() — ログイン済みかどうかの判定。"""

    def test_returns_false_when_continue_button_is_shown(self, tmp_path):
        """「サインインで続行」ボタンが見えていれば、ログイン済みではない。"""
        elements: dict[tuple[str, str], list[Any]] = {
            _key(LoginPage.CONTINUE_BTN): [_element("サインインで続行")],
            _key(AppPage.APP_SHELL): [_mock_element()],
        }
        driver = _make_driver(elements)
        driver.current_url = "https://app.box.com/folder/0"
        box = Box()
        box.session = _make_session(tmp_path, driver)

        assert box._is_logged_in() is False

    def test_returns_false_on_microsoft_account_url(self, tmp_path):
        """Microsoft のアカウント選択画面にいる間は、ログイン済みではない。"""
        elements: dict[tuple[str, str], list[Any]] = {
            _key(AppPage.APP_SHELL): [_mock_element()],
        }
        driver = _make_driver(elements)
        driver.current_url = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
        box = Box()
        box.session = _make_session(tmp_path, driver)

        assert box._is_logged_in() is False

    def test_returns_true_when_app_shell_is_shown(self, tmp_path):
        """目印（アカウントアイコン）があって URL が app.box.com ならログイン済み。"""
        elements: dict[tuple[str, str], list[Any]] = {
            _key(AppPage.APP_SHELL): [_mock_element()],
        }
        driver = _make_driver(elements)
        driver.current_url = "https://app.box.com/folder/0"
        box = Box()
        box.session = _make_session(tmp_path, driver)

        assert box._is_logged_in() is True
