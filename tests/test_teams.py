"""Teams の Webhook 通知を、手元に立てた HTTP サーバーで受けて確かめる。"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from comken import dry_run
from comken.exceptions import TeamsError
from comken.toolbox.teams import CardColor, TeamsNotifier

# 鍵の代わり。エラー文やログに出ていないことを確かめる
SECRET = "sig=himitsu0123456789"


class _Handler(BaseHTTPRequestHandler):
    """受けた本文をためて、決めた状態コードを返すだけの受け口。"""

    status_code = 202
    received: list[dict[str, object]]

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        type(self).received.append(json.loads(self.rfile.read(length)))
        self.send_response(type(self).status_code)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # 受けた記録を画面に出さない
        pass


@pytest.fixture
def server() -> Iterator[str]:
    _Handler.status_code = 202
    _Handler.received = []
    http_server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{http_server.server_port}/workflows/x?{SECRET}"
    http_server.shutdown()
    http_server.server_close()


def _texts(message: dict[str, object]) -> list[tuple[str, str]]:
    """受けたメッセージから、（文字, 行間）を上から順に取り出す。"""
    attachments = message["attachments"]
    assert isinstance(attachments, list)
    blocks = attachments[0]["content"]["body"]
    return [(block["text"], block.get("spacing", "")) for block in blocks]


class TestTeamsNotifier:
    def test_sends_title_and_each_line_of_body(self, server):
        """改行が消えないよう 1 行を 1 つの文字の欄にし、空行のあとだけ間を空ける。"""
        TeamsNotifier(server).send("集計 失敗", "1 行目\n2 行目\n\n詳細", color=CardColor.RED)

        (message,) = _Handler.received
        assert message["type"] == "message"
        attachment = message["attachments"][0]  # type: ignore[index]  # 受けた JSON の中身
        assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
        assert attachment["content"]["body"][0]["color"] == "Attention"
        assert _texts(message) == [
            ("集計 失敗", ""),
            ("1 行目", "None"),
            ("2 行目", "None"),
            ("詳細", "Medium"),
        ]

    @pytest.mark.parametrize(
        ("status_code", "message"),
        [
            (401, "すべてのユーザー"),
            (403, "すべてのユーザー"),
            (404, "URL を写し直して"),
            (500, "実行履歴"),
        ],
    )
    def test_rejected_request_tells_what_to_do(self, server, status_code, message):
        _Handler.status_code = status_code

        with pytest.raises(TeamsError, match=message) as error:
            TeamsNotifier(server).send("通知")

        assert f"HTTP {status_code}" in str(error.value)
        assert SECRET not in str(error.value)

    def test_connection_error_does_not_show_url(self):
        """つながらないときのエラー文にも、トレースバックの元の例外にも URL を出さない。"""
        with pytest.raises(TeamsError, match="ネットワーク") as error:
            TeamsNotifier(f"http://127.0.0.1:9/x?{SECRET}").send("通知")

        assert SECRET not in str(error.value)
        assert error.value.__cause__ is None
        assert error.value.__suppress_context__

    def test_dry_run_does_not_send(self, server, caplog):
        caplog.set_level("INFO")
        with dry_run():
            TeamsNotifier(server).send("集計 完了", "本文")

        assert _Handler.received == []
        assert "Teams に送信: 集計 完了" in caplog.text
        assert SECRET not in caplog.text
