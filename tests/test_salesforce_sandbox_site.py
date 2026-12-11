"""``site_for(url, sandbox=True)``（本番の URL からサンドボックスの組織を引く）のテスト。

API 側（``comken.toolbox.salesforce.sites``）とブラウザ側
（``comken.toolbox.browser.sites.salesforce``）の両方が、同じ規則で動くことを確かめる。
"""

from __future__ import annotations

import pytest

from comken.exceptions import SalesforceError
from comken.toolbox.browser.sites import salesforce as browser_sites
from comken.toolbox.salesforce import sites as api_sites
from comken.toolbox.salesforce.auth.oauth_refresh import RefreshTokenOAuth
from comken.toolbox.salesforce.client import SalesforceBase
from comken.toolbox.salesforce.hosts import host_of

REPORT_PATH = "/lightning/r/Report/00O5g00000ABCDEfgh/view"
PRODUCTION_URL = f"https://example.my.salesforce.com{REPORT_PATH}"
SANDBOX_URL = f"https://example--sandbox.sandbox.my.salesforce.com{REPORT_PATH}"

BOTH_SIDES = pytest.mark.parametrize("sites", [api_sites, browser_sites], ids=["api", "browser"])


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (PRODUCTION_URL, "example.my.salesforce.com"),
        # ブラウザのアドレスバーの URL（Lightning）は My Domain の形に読み替える
        (f"https://example.lightning.force.com{REPORT_PATH}", "example.my.salesforce.com"),
        (
            f"https://example--sandbox.sandbox.lightning.force.com{REPORT_PATH}",
            "example--sandbox.sandbox.my.salesforce.com",
        ),
        # 大文字小文字・前後の空白は無視する
        (f"  HTTPS://Example.My.Salesforce.com{REPORT_PATH}  ", "example.my.salesforce.com"),
        # ほかのホストはそのまま
        ("https://other.example.com/x", "other.example.com"),
    ],
)
def test_host_of_normalizes_lightning_to_my_domain(url: str, expected: str) -> None:
    assert host_of(url) == expected


@BOTH_SIDES
def test_default_returns_the_organization_of_the_url(sites) -> None:
    assert sites.site_for(PRODUCTION_URL).__name__ == "Solution"
    assert sites.site_for(SANDBOX_URL).__name__ == "SolutionSandbox"


@BOTH_SIDES
def test_sandbox_true_returns_sandbox_of_production_url(sites) -> None:
    assert sites.site_for(PRODUCTION_URL, sandbox=True).__name__ == "SolutionSandbox"


@BOTH_SIDES
def test_sandbox_true_keeps_a_url_that_is_already_sandbox(sites) -> None:
    assert sites.site_for(SANDBOX_URL, sandbox=True).__name__ == "SolutionSandbox"


@BOTH_SIDES
def test_lightning_urls_are_read_as_the_same_organization(sites) -> None:
    production = f"https://example.lightning.force.com{REPORT_PATH}"
    sandbox = f"https://example--sandbox.sandbox.lightning.force.com{REPORT_PATH}"

    assert sites.site_for(production).__name__ == "Solution"
    assert sites.site_for(production, sandbox=True).__name__ == "SolutionSandbox"
    assert sites.site_for(sandbox).__name__ == "SolutionSandbox"


@BOTH_SIDES
def test_unknown_organization_is_an_error_even_with_sandbox(sites) -> None:
    with pytest.raises(SalesforceError, match="組織が登録されていません"):
        sites.site_for("https://other.my.salesforce.com/x", sandbox=True)


@BOTH_SIDES
def test_sandbox_true_without_a_registered_sandbox_is_an_error(sites, monkeypatch) -> None:
    production = sites.site_for(PRODUCTION_URL)
    sandbox_url_name = "SANDBOX_DOMAIN_URL" if sites is api_sites else "SANDBOX_BASE_URL"
    monkeypatch.setattr(production, sandbox_url_name, "")

    with pytest.raises(SalesforceError, match="サンドボックスが登録されていません"):
        sites.site_for(PRODUCTION_URL, sandbox=True)
    # sandbox=False（既定）には影響しない
    assert sites.site_for(PRODUCTION_URL) is production


def test_api_and_browser_pairings_point_at_matching_organizations() -> None:
    """API 側とブラウザ側で、本番と対のサンドボックスが同じ組織を指す。"""
    api_pair = api_sites.site_for(PRODUCTION_URL), api_sites.site_for(PRODUCTION_URL, sandbox=True)
    browser_pair = (
        browser_sites.site_for(PRODUCTION_URL),
        browser_sites.site_for(PRODUCTION_URL, sandbox=True),
    )

    assert [site.__name__ for site in api_pair] == [site.__name__ for site in browser_pair]
    assert browser_pair[1].BASE_URL == api_pair[1].DOMAIN_URL


class TestSandboxOfSameClass:
    """本番とサンドボックスを 1 つの組織クラスで持つ（``Solution(sandbox=True)``）。"""

    def test_api_sandbox_instance_uses_sandbox_url_and_credentials(self, monkeypatch) -> None:
        created: list[tuple[str, str]] = []

        def _from_credentials(domain_url: str, prefix: str) -> object:
            created.append((domain_url, prefix))
            return object()

        monkeypatch.setattr(RefreshTokenOAuth, "from_credentials", _from_credentials)
        monkeypatch.setattr(api_sites.Solution, "_authenticate", lambda self: None)

        client = api_sites.Solution(sandbox=True)

        assert type(client) is api_sites.Solution.sandbox_class()
        assert isinstance(client, api_sites.Solution), "本番のクラスの設定を引き継ぐ"
        assert created == [
            (api_sites.Solution.SANDBOX_DOMAIN_URL, api_sites.Solution.SANDBOX_CREDENTIAL_PREFIX)
        ]

    def test_browser_sandbox_instance_uses_sandbox_url_and_session_name(self) -> None:
        site = browser_sites.Solution(sandbox=True)

        assert site.BASE_URL == browser_sites.Solution.SANDBOX_BASE_URL
        assert site.CREDENTIAL_PREFIX == browser_sites.Solution.SANDBOX_CREDENTIAL_PREFIX
        assert site.NAME == "salesforce_solution_sandbox", "本番とブラウザのセッションを分ける"

    @BOTH_SIDES
    def test_sandbox_class_is_made_once(self, sites) -> None:
        sandbox = sites.Solution.sandbox_class()

        assert sites.Solution.sandbox_class() is sandbox
        assert sandbox.sandbox_class() is sandbox, "サンドボックスのサンドボックスは自分自身"
        assert sandbox.__name__ == "SolutionSandbox"

    def test_organization_without_sandbox_cannot_open_sandbox(self) -> None:
        class _NoSandbox(SalesforceBase):
            DOMAIN_URL = "https://nosandbox.my.salesforce.com"
            OWNER = "test_salesforce_sandbox_site / テスト"

        with pytest.raises(SalesforceError, match="サンドボックスが登録されていません"):
            _NoSandbox(sandbox=True)

    @BOTH_SIDES
    def test_sites_list_sandbox_right_after_production(self, sites) -> None:
        assert list(sites.SITES) == [sites.Solution, sites.Solution.sandbox_class()]

    def test_sandbox_of_project_class_stays_in_project_module(self) -> None:
        """利用側の組織クラスのサンドボックスを、comken の中のクラスとして扱わない。

        comken の中のクラスは OWNER の確認を免除されるので、免除が広がらないようにする。
        """

        class _Mine(SalesforceBase):
            DOMAIN_URL = "https://mine.my.salesforce.com"
            SANDBOX_DOMAIN_URL = "https://mine--dev.sandbox.my.salesforce.com"
            OWNER = "test_salesforce_sandbox_site / テスト"

        assert _Mine.sandbox_class().__module__ == _Mine.__module__
