"""ams サイト雛形の LoginPage / ChangePasswordPage のテスト。

パスワード期限切れで変更画面へ飛ばされたときの分岐だけを確かめる
（実際の Edge は起動せず、tests/test_browser.py と同じ方針で WebDriver をモックする）。
"""

from unittest.mock import MagicMock

import pytest
from selenium.common.exceptions import NoSuchElementException

from comken.exceptions import LoginFailedError, PasswordRejectedError
from comken.toolbox.browser import BrowserOptions, DownloadDir
from comken.toolbox.browser.management.sessions import BrowserSession
from comken.toolbox.browser.sites.ams.pages.change_password_page import ChangePasswordPage
from comken.toolbox.browser.sites.ams.pages.customer_list_page import CustomerListPage
from comken.toolbox.browser.sites.ams.pages.device_screen_page import DeviceScreenPage
from comken.toolbox.browser.sites.ams.pages.login_page import LoginPage
from comken.toolbox.browser.sites.ams.pages.secure_page import SecurePage
from comken.toolbox.browser.sites.ams.site import AMS


def _make_login_page(tmp_path, current_url_after_login: str) -> LoginPage:
    """ログインボタンを押した後の current_url を差し替えた LoginPage を作る。"""
    session = BrowserSession(
        name="test",
        options=BrowserOptions(),
        download_dir=DownloadDir(path=tmp_path / "dl"),
        profile_dir=None,
    )
    session._driver = MagicMock()
    session._driver.current_url = current_url_after_login
    # 要素探しの既定は「要素なし」。ログインエラー表示ありのテストだけ
    # 個別に find_elements を上書きする（エラー表示を読むのは find_elements）
    session._driver.find_element.side_effect = NoSuchElementException()
    session._driver.find_elements.return_value = []
    session._site = AMS()
    page = LoginPage(session)
    page._wait = MagicMock()  # click/input の要素待機を素通りさせる
    return page


class TestLoginPasswordExpiry:
    """current_url によるパスワード期限切れの検知。"""

    def test_returns_secure_page_when_not_redirected(self, tmp_path):
        """URL が変わらなければ通常どおり SecurePage。"""
        page = _make_login_page(tmp_path, current_url_after_login=f"{AMS.BASE_URL}/home")

        result = page.login("user01", "password")

        assert isinstance(result, SecurePage)

    def test_returns_change_password_page_when_redirected(self, tmp_path):
        """変更画面の PATH を含む URL に飛ばされたら ChangePasswordPage。"""
        redirected_url = f"{AMS.BASE_URL}{ChangePasswordPage.PATH}"
        page = _make_login_page(tmp_path, current_url_after_login=redirected_url)

        result = page.login("user01", "password")

        assert isinstance(result, ChangePasswordPage)


class TestLoginFailure:
    """login() — 単純な認証情報間違い（期限切れとは別）を LoginFailedError として伝える。"""

    def test_raises_login_failed_when_error_shown(self, tmp_path):
        """URL は変わらずエラー表示が出ていれば LoginFailedError（サイト側の文言つき）。"""
        page = _make_login_page(tmp_path, current_url_after_login=f"{AMS.BASE_URL}/login")
        error_element = MagicMock()
        error_element.text = "ユーザー名またはパスワードが違います"
        page.session._driver.find_elements.return_value = [error_element]

        with pytest.raises(LoginFailedError, match="ユーザー名またはパスワードが違います"):
            page.login("user01", "wrong-password")

    def test_returns_secure_page_when_no_error_shown(self, tmp_path):
        """エラー表示が無ければ従来どおり SecurePage（回帰確認、要素探しの既定値）。"""
        page = _make_login_page(tmp_path, current_url_after_login=f"{AMS.BASE_URL}/home")

        result = page.login("user01", "password")

        assert isinstance(result, SecurePage)


# 非同期で少し遅れて出るエラー表示のレースコンディション回帰テストは
# tests/test_browser.py の TestPage.test_wait_for_result_* に集約してある
# （wait_for_result() 自体の待機ロジックなので、サイトごとに複製しない）。


class TestLoginButtonSkip:
    """ログインボタンが既に消えている場合（非同期で先にログインが進んだ場合）の扱い。"""

    def test_skips_click_when_login_button_not_found(self, tmp_path):
        """ボタンが見つからなければクリックを省略し、そのまま画面判定へ進む。"""
        page = _make_login_page(tmp_path, current_url_after_login=f"{AMS.BASE_URL}/home")
        page.click = MagicMock()

        result = page.login("user01", "password")

        page.click.assert_not_called()
        assert isinstance(result, SecurePage)

    def test_clicks_login_button_when_present(self, tmp_path):
        """ボタンが見つかれば、従来どおりクリックしてから画面判定へ進む。"""
        page = _make_login_page(tmp_path, current_url_after_login=f"{AMS.BASE_URL}/home")
        page.click = MagicMock()

        def find_element_side_effect(by, value):
            if (by, value) == tuple(page.LOGIN_BTN):
                return MagicMock()
            raise NoSuchElementException()

        page.session._driver.find_element.side_effect = find_element_side_effect

        result = page.login("user01", "password")

        page.click.assert_called_once_with(page.LOGIN_BTN)
        assert isinstance(result, SecurePage)


class TestChangePasswordPageSubmission:
    """submit_new_password() — サイト側の拒否を PasswordRejectedError として伝える。"""

    def _make_change_password_page(self, tmp_path) -> ChangePasswordPage:
        session = BrowserSession(
            name="test",
            options=BrowserOptions(),
            download_dir=DownloadDir(path=tmp_path / "dl"),
            profile_dir=None,
        )
        session._driver = MagicMock()
        session._site = AMS()
        page = ChangePasswordPage(session)
        page._wait = MagicMock()  # click/input/read_text の要素待機を素通りさせる
        return page

    def test_returns_secure_page_when_site_accepts(self, tmp_path):
        """エラー表示が無ければ、通常どおり SecurePage を返す。"""
        page = self._make_change_password_page(tmp_path)
        page.session._driver.find_element.side_effect = NoSuchElementException()
        page.session._driver.find_elements.return_value = []

        result = page.submit_new_password("New-Pass1!")

        assert isinstance(result, SecurePage)

    def test_raises_password_rejected_when_site_shows_error(self, tmp_path):
        """エラー表示があれば PasswordRejectedError（サイト側の文言つき）を送出する。"""
        page = self._make_change_password_page(tmp_path)
        error_element = MagicMock()
        error_element.text = "パスワードには記号を含めてください"
        page.session._driver.find_elements.return_value = [error_element]

        with pytest.raises(PasswordRejectedError, match="記号"):
            page.submit_new_password("weak")

    # 非同期で少し遅れて出る拒否表示のレースコンディション回帰テストは
    # tests/test_browser.py の TestPage.test_wait_for_result_* に集約してある
    # （wait_for_result() 自体の待機ロジックなので、サイトごとに複製しない）。


def _make_customer_list_page(tmp_path) -> CustomerListPage:
    session = BrowserSession(
        name="test",
        options=BrowserOptions(),
        download_dir=DownloadDir(path=tmp_path / "dl"),
        profile_dir=None,
    )
    session._driver = MagicMock()
    session._site = AMS()
    page = CustomerListPage(session)
    page._wait = MagicMock()  # click/input/wait_visible の要素待機を素通りさせる
    return page


class TestCustomerListPageOpenDeviceScreen:
    """open_device_screen() — 装置リンクの有無で戻り値の型が変わる分岐。"""

    def test_returns_device_screen_when_link_present(self, tmp_path):
        """装置リンクがあればクリックして DeviceScreenPage を返す。"""
        page = _make_customer_list_page(tmp_path)
        page.session._driver.find_element.side_effect = None
        page.session._driver.find_element.return_value = MagicMock()  # 装置リンクあり
        page.click = MagicMock()

        result = page.open_device_screen()

        page.click.assert_called_once_with(page.DEVICE_LINK)
        assert isinstance(result, DeviceScreenPage)

    def test_returns_self_when_link_missing(self, tmp_path):
        """装置がそのお客様に紐づいていなければ、遷移せず自分自身を返す。"""
        page = _make_customer_list_page(tmp_path)
        page.session._driver.find_element.side_effect = NoSuchElementException()
        page.click = MagicMock()

        result = page.open_device_screen()

        page.click.assert_not_called()
        assert result is page
