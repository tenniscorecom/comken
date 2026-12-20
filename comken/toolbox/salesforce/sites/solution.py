"""comken/toolbox/salesforce/sites/solution.py — Solution 組織

※ URL は**ダミー**。配置するときに実際の値へ書き換える（詳細は sites/__init__.py）。

この組織でしか通じないもの（レポート ID・オブジェクトの API 参照名・独自の手順）を
ここに置く。共通の操作は `SalesforceBase` 側にあるので書かない。
"""

from comken.toolbox.salesforce.client import SalesforceBase


class Solution(SalesforceBase):
    """Solution 組織のクライアント。

    使い方:
        with Solution() as sf:
            rows = sf.report.get("00O...")

        with Solution(sandbox=True) as sf:   # この組織のサンドボックス
            ...
    """

    # comken 配下の組織クラスは、管理者が昇格を判断した印として OWNER = "comken" を書く。
    # プロジェクト側で定義した組織クラスは「プロジェクト名 / 担当者」の形式で書く。
    OWNER = "comken"

    # My Domain の URL。Production は「<組織>.my」の形になる。
    # 組織で固定なので config.ini には置かない（環境で変わる値だけを config.ini へ）
    # TODO: 配置するときに実際の URL へ置き換える
    DOMAIN_URL = "https://example.my.salesforce.com"

    # 認証情報のサイト名。DPAPI には solution（サイト名）→ api_client_id /
    # api_client_secret（項目名）の形で入る（入れ子の {サイト名: {項目名: 値}}）。
    # 別の登録に切り替えるときだけ Solution(prefix=...) で渡す
    CREDENTIAL_PREFIX = "solution"

    # 表示用の日本語名。sf sites / sf setup で一覧・確認に使う
    DISPLAY_NAME = "Solution 組織"

    # この組織のサンドボックス。Solution(sandbox=True) でつなぐ。
    # URL はサンドボックスにログインしたときの My Domain をそのまま書く。
    # TODO: 配置するときに実際の URL へ置き換える
    SANDBOX_DOMAIN_URL = "https://example--sandbox.sandbox.my.salesforce.com"
    # DPAPI には solution_sandbox（サイト名）→ api_client_id / api_client_secret
    # （項目名）の形で入る
    SANDBOX_CREDENTIAL_PREFIX = "solution_sandbox"

    # 組織が対応している API バージョン。既定と違うときだけ上書きする
    # API_VERSION = "67.0"
