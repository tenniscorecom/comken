r"""comken/toolbox/salesforce/auth/rotation.py — Salesforce 認証情報の定期ローテーション

ローテーションは既定で無効。同じ ECA を複数 PC で使う場合、有効にしてよいのは1台だけ。
DPAPI は Windows ユーザーと PC に紐付くため、実行した PC だけが新しい secret を持ち、
他の PC は旧資格情報の30日猶予後に接続できなくなるためである。

REST レスポンスの正確なスキーマは公式リファレンスで確認できていない。
社内環境で確認してフィールド名が異なった場合に1箇所だけ直せるよう、取り出しは
``staged_credentials_of`` に集約している。
"""

import datetime
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from comken.core.dates import today as local_today
from comken.exceptions import (
    CredentialError,
    CredentialNotFoundError,
    SalesforceError,
)
from comken.toolbox.credentials import load_credential
from comken.toolbox.credentials.store import save_credentials
from comken.toolbox.salesforce.client import SalesforceBase

logger = logging.getLogger(__name__)


def _credential_rotation_error(detail: str) -> SalesforceError:
    """``SalesforceError`` の「consumer key / secret のローテーションを安全に完了できない」文言。"""
    return SalesforceError(
        "Salesforce の認証情報をローテーションできませんでした。\n"
        f"{detail}\n"
        "旧認証情報はまだ有効です。Salesforce の ECA 設定、API レスポンス、"
        "DPAPI の保存先を確認してください。"
        "\n対処: Salesforce の ECA 設定・API レスポンス・DPAPI の保存先を確認してください。"
    )


DEFAULT_ROTATION_INTERVAL_DAYS = 60
ROTATION_COMPONENT = "credential_rotation"


class SalesforceCredentialRotator:
    """ECA の資格情報を、期限到来時だけ安全な順序でローテーションする。

    ``is_enabled`` は config.ini の明示設定から渡す。既定で無効なのは、DPAPI が
    Windows ユーザーと PC に紐付き、同じ ECA を使う他 PC へ新 secret を配れないため。
    同じ ECA を複数 PC で使う場合、有効にしてよいのは1台だけである。
    """

    def __init__(
        self,
        client: SalesforceBase,
        app_id: str,
        credential_prefix: str,
        is_enabled: bool = False,
        interval_days: int = DEFAULT_ROTATION_INTERVAL_DAYS,
        credential_path: Path | None = None,
    ) -> None:
        """ローテーションに使う Salesforce クライアントと保存先の設定を持つ。

        Args:
            client: Salesforce API を呼ぶためのクライアント。
            app_id: ローテーション対象の ECA の ID。
            credential_prefix: DPAPI に保存する認証情報の prefix（サイト名）。
            is_enabled: ローテーションを行うかどうか。config.ini の明示設定。
            interval_days: 何日ごとにローテーションするか。
            credential_path: 認証情報の保存先。省略時は既定の位置。
        """
        self._client = client
        self._app_id = app_id
        self._credential_prefix = credential_prefix
        self._is_enabled = is_enabled
        self._interval_days = interval_days
        self._credential_path = credential_path

    def rotate_if_due(self, today: datetime.date | None = None) -> bool:
        """有効かつ指定日数を過ぎていれば実行し、実行したかを返す。"""
        # 実行の可否は config.ini の明示設定だけで決める（既定で無効な理由はクラスの docstring）。
        if not self._is_enabled:
            logger.debug(
                "ローテーションは無効なのでスキップします: prefix=%s", self._credential_prefix
            )
            return False
        # 判定基準日は、引数で指定がなければ実行日のローカル日付を使う。
        rotation_date = today or local_today()
        # 期限前なら何もしない。期限判定は DPAPI に保存された
        # 最終ローテーション日だけを見るので、期限前は Salesforce に
        # 一切問い合わせない。
        if not self._is_due(rotation_date):
            logger.debug(
                "ローテーション期限内なのでスキップします: prefix=%s 判定日=%s 間隔=%d日",
                self._credential_prefix,
                rotation_date,
                self._interval_days,
            )
            return False
        logger.debug(
            "ローテーション期限切れなので実行します: prefix=%s app_id=%s 判定日=%s",
            self._credential_prefix,
            self._app_id,
            rotation_date,
        )
        self._rotate(rotation_date)
        logger.info(
            "Salesforce の資格情報をローテーションしました: prefix=%s 実行日=%s",
            self._credential_prefix,
            rotation_date,
        )
        return True

    def _is_due(self, today: datetime.date) -> bool:
        """最終ローテーション日から指定日数が経っているか判定する。"""
        logger.debug(
            "最終ローテーション日を DPAPI から読みます: prefix=%s path=%s",
            self._credential_prefix,
            self._credential_path,
        )
        try:
            raw_date = load_credential(
                self._credential_prefix, "last_rotation_date", self._credential_path
            )
        except CredentialNotFoundError:
            # 最終ローテーション日が無いのは、まだ一度もローテーションして
            # いないとき。初回は必ず実行対象にする。
            logger.debug(
                "最終ローテーション日が未保存なので初回として実行対象にします: prefix=%s",
                self._credential_prefix,
            )
            return True
        try:
            last_rotation_date = datetime.date.fromisoformat(raw_date)
        except ValueError as error:
            # 保存された日付が壊れている。日付だけ読み直しても直らないので、
            # 利用者へ直す方法を提示して止める（黙って既定値にしない）。
            raise _credential_rotation_error(
                f"最終ローテーション日が YYYY-MM-DD 形式ではありません: {raw_date}"
            ) from error
        # 経過日数を日数で比べ、間隔以上の日数が経過していれば期限切れ。
        elapsed_days = (today - last_rotation_date).days
        logger.debug(
            "最終ローテーションからの経過日数: %d日（間隔=%d日 最終=%s）",
            elapsed_days,
            self._interval_days,
            last_rotation_date,
        )
        return elapsed_days >= self._interval_days

    def _rotate(self, rotation_date: datetime.date) -> None:
        """資格情報をローテーションする（保存してから Salesforce 側を切り替える）。"""
        logger.debug("既存の資格情報を取得します: app_id=%s", self._app_id)
        # まず現在の資格情報を取り、consumer ID を求める。
        # 以降の staged 作成・切り替えは、consumer ID を含むパスで行う。
        credentials_response, _ = self._client.request(
            "GET",
            self._client.data_path(f"/apps/oauth/credentials/{self._app_id}"),
            component=ROTATION_COMPONENT,
        )
        consumer_id = consumer_id_of(credentials_response)
        base_path = self._client.data_path(f"/apps/oauth/credentials/{self._app_id}/{consumer_id}")
        logger.debug("staged な新資格情報を作成します: consumer_id=%s", consumer_id)
        # staged を作ると、新しい consumer key / secret が発行されるが、
        # この時点では本番の認証情報は切り替わっていない。
        response, _ = self._client.request(
            "POST", f"{base_path}/staged", component=ROTATION_COMPONENT
        )
        staged = staged_credentials_of(response)
        logger.debug("staged な新資格情報を受け取りました: staged_id=%s", staged.staged_id)

        # 保存前に rotate すると、新 secret を失ったまま旧 secret の猶予だけが進む。
        # 3値を一括保存できた場合に限って Salesforce 側を切り替える。
        logger.debug(
            "新しい資格情報3件（api_client_id / api_client_secret / last_rotation_date）を"
            "DPAPI へ保存します: prefix=%s path=%s",
            self._credential_prefix,
            self._credential_path,
        )
        try:
            save_credentials(
                {
                    self._credential_prefix: {
                        "api_client_id": staged.consumer_key,
                        "api_client_secret": staged.consumer_secret,
                        "last_rotation_date": rotation_date.isoformat(),
                    }
                },
                self._credential_path,
            )
        except (CredentialError, OSError) as error:
            raise _credential_rotation_error(
                f"新しい認証情報を DPAPI へ保存できませんでした: {error}"
            ) from error

        logger.debug(
            "DPAPI への保存が完了したので Salesforce 側を切り替えます: staged_id=%s",
            staged.staged_id,
        )
        self._client.request(
            "PATCH",
            f"{base_path}/staged/{staged.staged_id}",
            body={"command": "rotate"},
            component=ROTATION_COMPONENT,
        )
        logger.debug("Salesforce 側の切り替えが完了しました: staged_id=%s", staged.staged_id)


@dataclass(frozen=True)
class _StagedCredentials:
    staged_id: str
    consumer_key: str
    consumer_secret: str


def staged_credentials_of(response: dict[str, Any] | list[Any] | str | None) -> _StagedCredentials:
    """未確認のレスポンススキーマから必要な3項目を取り出す唯一の場所。"""
    if not isinstance(response, dict):
        raise _credential_rotation_error(
            "staged 作成 API の応答が JSON オブジェクトではありません。"
        )
    try:
        return _StagedCredentials(
            staged_id=str(response["id"]),
            consumer_key=str(response["consumerKey"]),
            consumer_secret=str(response["consumerSecret"]),
        )
    except KeyError as error:
        raise _credential_rotation_error(
            f"staged 作成 API の応答に必要な項目がありません: {error.args[0]}"
        ) from error


def consumer_id_of(response: dict[str, Any] | list[Any] | str | None) -> str:
    """未確認の資格情報一覧スキーマから consumer ID を取り出す唯一の場所。"""
    candidate = response[0] if isinstance(response, list) and response else response
    if not isinstance(candidate, dict) or "consumerId" not in candidate:
        raise _credential_rotation_error("資格情報取得 API の応答に consumerId がありません。")
    return str(candidate["consumerId"])
