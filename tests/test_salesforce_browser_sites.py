"""comken.toolbox.browser.sites.salesforce のテスト。

comken.toolbox.salesforce.sites.site_for() のブラウザ版。判定方法が同じなので、
tests/test_salesforce.py の TestSiteFor と対になるテストにしてある。
"""

import pytest

from comken.exceptions import SalesforceError
from comken.toolbox.browser.sites.salesforce import (
    SITES,
    SalesforceReportBrowser,
    Solution,
    site_for,
)
from comken.toolbox.salesforce.sites import Solution as SolutionApi

# Solution のサンドボックス（Solution(sandbox=True) で作られるクラス）
SolutionSandbox = Solution.sandbox_class()
SolutionSandboxApi = SolutionApi.sandbox_class()


class TestOrgClasses:
    """組織ごとのブラウザサイトクラス — URLはAPI側のDOMAIN_URLをそのまま使う。"""

    def test_solution_uses_api_side_domain(self):
        assert Solution.BASE_URL == SolutionApi.DOMAIN_URL

    def test_solution_sandbox_uses_api_side_domain(self):
        assert SolutionSandbox.BASE_URL == SolutionSandboxApi.DOMAIN_URL

    def test_solution_uses_api_side_credential_prefix(self):
        assert Solution.CREDENTIAL_PREFIX == SolutionApi.CREDENTIAL_PREFIX

    def test_org_classes_have_distinct_names(self):
        """PROFILE_ROOT/<NAME>/ でログイン状態が分かれるため、NAME は必ず別にする。"""
        names = [site.NAME for site in SITES]
        assert len(names) == len(set(names))

    def test_org_classes_are_salesforce_browser_sites(self):
        for site in SITES:
            assert issubclass(site, SalesforceReportBrowser)

    def test_sites_order_is_deterministic_solution_then_sandbox(self):
        """``SITES`` はモジュール名昇順。``base.py`` の ``SalesforceReportBrowser``
        は ``find_subclasses`` 内の ``cls is base`` 判定で土台クラスとして除外される
        （組織として直接起動する想定ではないため）。結果として ``Solution →
        SolutionSandbox`` の順になる。
        """
        assert (Solution, SolutionSandbox) == SITES

    def test_base_class_is_excluded_from_sites(self):
        """``SalesforceReportBrowser`` は ``cls is base`` の判定で SITES に入らない
        （include 判定より ``find_subclasses`` 内部の除外が優先される）。
        """
        from comken.toolbox.browser.sites.salesforce.base import (
            SalesforceReportBrowser as _Base,
        )

        assert _Base not in SITES


class TestSiteFor:
    """レポートの URL から、ブラウザ経由でつなぐ組織を決める。"""

    def test_url_of_a_registered_org(self):
        url = f"{SolutionSandbox.BASE_URL}/lightning/r/Report/00O5g00000ABCDE/view"
        assert site_for(url) is SolutionSandbox

    def test_host_case_is_ignored(self):
        assert site_for(SolutionSandbox.BASE_URL.upper()) is SolutionSandbox

    def test_surrounding_spaces_are_ignored(self):
        url = f"  {SolutionSandbox.BASE_URL}/lightning  "
        assert site_for(url) is SolutionSandbox

    def test_unknown_domain_raises(self):
        with pytest.raises(SalesforceError) as error:
            site_for("https://other.my.salesforce.com/lightning/r/Report/00O/view")
        assert SolutionSandbox.BASE_URL in str(error.value)

    def test_report_id_alone_raises(self):
        with pytest.raises(SalesforceError):
            site_for("00O5g00000ABCDE")

    def test_empty_raises(self):
        with pytest.raises(SalesforceError):
            site_for("")
