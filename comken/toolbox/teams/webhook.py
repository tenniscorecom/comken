"""comken/toolbox/teams/webhook.py — Teams のチャンネルへ、ワークフローの Webhook で送る。

Teams のワークフロー（Power Automate）の「Webhook 要求を受信したらチャネルに投稿する」で
作った URL へ、Adaptive Card の形で POST する。

**ワークフローの「フローをトリガーできるユーザー」は「すべてのユーザー」にする。**
組織内のユーザーに絞ると OAuth のトークンが要り、URL だけでは送れない（401 / 403 になる）。
その代わり URL を知っていれば誰でも投稿できるので、URL はパスワードと同じに扱い、
認証情報（DPAPI）に入れる。この部品も URL をログ・エラー文に出さない。
"""

import logging
from typing import Any

import requests

from comken.exceptions import TeamsError
from comken.runtime import dry_run_log, is_dry_run

logger = logging.getLogger(__name__)

# 返事を待つ秒数。ワークフローは受け付けた時点で 202 を返すので、長く待つ必要はない
TIMEOUT_SECONDS = 30
# 401 / 403: 「フローをトリガーできるユーザー」が「すべてのユーザー」になっていない
AUTH_STATUS_CODES = (401, 403)
# 404: URL の写し間違い、またはワークフローが消された・オフになっている
NOT_FOUND_STATUS_CODE = 404
# Adaptive Card の版。1.5 より新しい版は Teams で表示できないことがある
ADAPTIVE_CARD_VERSION = "1.4"


class CardColor:
    """``send()`` の ``color`` に渡す、タイトルの色。"""

    DEFAULT = "Default"
    BLUE = "Accent"
    GREEN = "Good"
    ORANGE = "Warning"
    RED = "Attention"


class TeamsNotifier:
    """1 つのチャンネル（1 つの Webhook URL）へメッセージを送る。

    使い方:
        from comken.toolbox.credentials import Credentials
        from comken.toolbox.teams import CardColor, TeamsNotifier

        notifier = TeamsNotifier(Credentials("teams_daily").webhook_url)
        notifier.send("売上集計 完了", "3,421 件を処理しました")
        notifier.send("売上集計 失敗", str(error), color=CardColor.RED)
    """

    def __init__(self, webhook_url: str) -> None:
        """
        Args:
            webhook_url: ワークフローの Webhook URL。認証情報から読んで渡す
                （コードや config.ini に書かない）。
        """
        self._url = webhook_url

    def send(self, title: str, body: str = "", color: str = CardColor.DEFAULT) -> None:
        """タイトルと本文を 1 件のメッセージとして送る。

        dry-run のときは送らず、タイトルだけをログに出す。

        Args:
            title: 太字で大きめに出る 1 行目。
            body: 本文。改行はそのまま改行として表示される。省略するとタイトルだけ。
            color: タイトルの色（``CardColor``）。失敗の通知なら ``CardColor.RED``。

        Raises:
            TeamsError: 送れなかった（URL の誤り・ワークフローの設定・ネットワーク）。
        """
        if is_dry_run():
            dry_run_log("Teams に送信: %s", title)
            return
        payload = _build_message(title, body, color)
        try:
            response = requests.post(self._url, json=payload, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as error:
            # requests のエラー文には URL（鍵の sig= を含む）が入るので、種類の名前だけを出す。
            # from None にするのも同じ理由（元の例外をつなぐと、トレースバックに URL が出る）
            raise TeamsError(
                f"Teams に送れませんでした（{type(error).__name__}）。\n"
                "対処: ネットワークにつながっているか確認してください。"
                "社内のプロキシを通す必要があるなら、管理者に確認してください。"
            ) from None
        if not response.ok:
            raise TeamsError(_status_message(response.status_code))
        logger.info("Teams に送りました: %s", title)


def _build_message(title: str, body: str, color: str) -> dict[str, Any]:
    """ワークフローのテンプレートが受け取る形（Adaptive Card を添付したメッセージ）を作る。"""
    # 外へ送る JSON なので、中身の型は Any で受ける（requests の json= が受け取る型に合わせる）
    blocks: list[dict[str, Any]] = [
        {
            "type": "TextBlock",
            "text": title,
            "weight": "Bolder",
            "size": "Medium",
            "color": color,
            "wrap": True,
        }
    ]
    # Teams は文字の中の 1 つの改行を改行として表示しないので、1 行を 1 つの TextBlock にする
    is_after_blank = False
    for line in body.splitlines():
        if not line.strip():
            is_after_blank = True
            continue
        # 空行のあとだけ少し間を空け、ほかの行は詰めて並べる
        spacing = "Medium" if is_after_blank else "None"
        blocks.append({"type": "TextBlock", "text": line, "wrap": True, "spacing": spacing})
        is_after_blank = False
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": ADAPTIVE_CARD_VERSION,
                    "msteams": {"width": "Full"},
                    "body": blocks,
                },
            }
        ],
    }


def _status_message(status_code: int) -> str:
    """送れなかったときの HTTP の状態から、非エンジニアが自分で直せる文を作る。"""
    if status_code in AUTH_STATUS_CODES:
        cause = (
            "ワークフローが、URL だけでの投稿を受け付けていません。\n"
            "対処: Teams のワークフローを開き、「Webhook 要求を受信したとき」の"
            "「フローをトリガーできるユーザー」を「すべてのユーザー」にして保存してください。"
        )
    elif status_code == NOT_FOUND_STATUS_CODE:
        cause = (
            "URL のワークフローが見つかりません。\n"
            "対処: ワークフローが消されたりオフになったりしていないか確認し、"
            "URL を写し直して認証情報を登録し直してください。"
        )
    else:
        cause = (
            "Teams 側で受け付けられませんでした。\n"
            "対処: しばらくしてからもう一度動かしてください。続くときは、"
            "Teams のワークフローの実行履歴にエラーが出ていないか確認してください。"
        )
    return f"Teams に送れませんでした（HTTP {status_code}）。{cause}"
