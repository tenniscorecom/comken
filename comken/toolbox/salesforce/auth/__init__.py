"""comken/toolbox/salesforce/auth/__init__.py — Salesforce の認証・認証情報管理。

以下をまとめている:

    oauth_refresh.py       RefreshTokenOAuth（Authorization Code + Refresh Token Flow、既定）
    rotation.py            SalesforceCredentialRotator（ECA 認証情報の定期ローテーション）

このパッケージは内部の整理のためのフォルダ分けであり、直接 import する
入口としては使わない。使うときは定義元のモジュールから import する
（`comken.toolbox.salesforce` には `RefreshTokenOAuth` を公開していない）:

    from comken.toolbox.salesforce.auth.oauth_refresh import RefreshTokenOAuth
"""
