"""Salesforce クライアントの配線を、HTTP をモックして検証する。"""

import contextlib
import json
import logging
from unittest.mock import MagicMock, patch

import pytest

from comken import dry_run
from comken.core.table import Table
from comken.exceptions import (
    CredentialError,
    CredentialNotFoundError,
    SalesforceAuthError,
    SalesforceError,
    SalesforceInsertError,
    SalesforceInsertStoppedError,
    SalesforceReportAccessDeniedError,
    SalesforceReportFormatError,
    SalesforceReportIDNotFoundError,
    SalesforceReportTruncatedError,
    SalesforceRequestError,
)
from comken.toolbox.credentials import store
from comken.toolbox.credentials.store import save_credentials
from comken.toolbox.csv import CSV
from comken.toolbox.salesforce import SalesforceBase
from comken.toolbox.salesforce.auth.oauth_refresh import RefreshTokenOAuth
from comken.toolbox.salesforce.cli import _site_selection_error
from comken.toolbox.salesforce.metrics import APIMetrics
from comken.toolbox.salesforce.report import report_id_from_url
from comken.toolbox.salesforce.sites import SITES, Solution, site_for

# Solution のサンドボックス（Solution(sandbox=True) で作られるクラス）
SolutionSandbox = Solution.sandbox_class()

DOMAIN_URL = "https://example.my.salesforce.com"
INSTANCE_URL = "https://example.my.salesforce.com"
DATA_PREFIX = "/services/data/v67.0"


class _TestSalesforceBase(SalesforceBase):
    """基底クライアントの共通動作を検証するための組織クラス。"""

    DOMAIN_URL = DOMAIN_URL
    CREDENTIAL_PREFIX = "test_salesforce"
    OWNER = "test_salesforce / テスト"


class TestReportIdFromUrl:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "https://example.my.salesforce.com/lightning/r/Report/00O5g00000ABCDE/view",
                "00O5g00000ABCDE",
            ),
            (
                "https://example.my.salesforce.com/lightning/r/Report/00O5g00000ABCDEfgh/view",
                "00O5g00000ABCDEfgh",
            ),
            ("00O5g00000ABCDE", "00O5g00000ABCDE"),
            ("  00O5g00000ABCDEfgh\n", "00O5g00000ABCDEfgh"),
            (
                "https://example.my.salesforce.com/00O5g00000ABCDE",
                "00O5g00000ABCDE",
            ),
        ],
    )
    def test_extracts_only_15_or_18_character_report_id(self, text, expected):
        assert report_id_from_url(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "https://example.my.salesforce.com/",
            "https://example.my.salesforce.com/00O1234",
            "00O5g00000ABCDEfg",
            "00O5g00000ABCDEfghi",
        ],
    )
    def test_raises_when_report_id_is_missing_or_has_an_intermediate_length(self, text):
        with pytest.raises(SalesforceReportIDNotFoundError):
            report_id_from_url(text)


def _response(status: int = 200, json_body: object = None, text: str = "", headers=None):
    """requests.Response の代わりに使うモックを作る。

    ``client._body_of`` は Content-Type が JSON でない本文を
    ``response.content`` から UTF-8 で復号するため、CSV 用の
    レスポンスモックでは ``content`` にもバイト列を入れる。
    JSON 用のレスポンスモックでは ``.json()`` の戻り値を直接見るので
    ``content`` の値は使わないが ``b""`` を入れて ``if not response.content``
    を成立させる（空 204 のときに None 判定を確実にするため）。
    """
    response = MagicMock()
    response.status_code = status
    if json_body is not None:
        body_text = text or json.dumps(json_body)
        response.text = body_text
        response.content = body_text.encode("utf-8")
        response.headers = headers or {"Content-Type": "application/json"}
        response.json.return_value = json_body
    else:
        response.text = text
        response.content = text.encode("utf-8") if text else b""
        response.headers = headers or {}
    return response


def _token_response(instance_url: str = INSTANCE_URL):
    return _response(json_body={"access_token": "TOKEN", "instance_url": instance_url})


@contextlib.contextmanager
def _salesforce(responses, token_responses=None):
    """モックした HTTP セッションを持つ Salesforce を作る。"""
    session = MagicMock()
    session.headers = {}
    session.request.side_effect = list(responses)
    tokens = list(token_responses) if token_responses else [_token_response() for _ in range(5)]
    with (
        patch("comken.toolbox.salesforce.client.requests.Session", return_value=session),
        patch(
            "comken.toolbox.salesforce.auth.oauth_refresh.requests.post", side_effect=tokens
        ) as post,
    ):
        client = _TestSalesforceBase(
            auth=RefreshTokenOAuth("CID", "RT", DOMAIN_URL), org_name="sandbox"
        )
        yield client, session, post


class TestSalesforceQuery:
    def test_sets_bearer_header_on_authentication(self):
        """認証すると Authorization ヘッダーが設定される。"""
        with _salesforce([]) as (client, session, _):
            assert session.headers["Authorization"] == "Bearer TOKEN"
            client.close()
        session.close.assert_called_once()

    def test_follows_next_records_url_and_strips_attributes(self):
        """done が偽なら次ページを辿り、attributes を落として返す。"""
        page1 = _response(
            json_body={
                "records": [{"Id": "1", "attributes": {"type": "Account"}}],
                "done": False,
                "nextRecordsUrl": f"{DATA_PREFIX}/query/01g000-2000",
            }
        )
        page2 = _response(json_body={"records": [{"Id": "2"}], "done": True})

        with _salesforce([page1, page2]) as (client, session, _):
            records = client.query("SELECT Id FROM Account")

        assert records == [{"Id": "1"}, {"Id": "2"}]
        second_url = session.request.call_args_list[1][0][1]
        assert second_url == f"{INSTANCE_URL}{DATA_PREFIX}/query/01g000-2000"

    def test_follows_absolute_next_records_url_without_prefixing_instance_url(self):
        """絶対 URL の nextRecordsUrl は instance_url を二重に付けずに辿る。"""
        next_url = f"{INSTANCE_URL}{DATA_PREFIX}/query/01g000-2000"
        page1 = _response(json_body={"records": [], "done": False, "nextRecordsUrl": next_url})
        page2 = _response(json_body={"records": [], "done": True})

        with _salesforce([page1, page2]) as (client, session, _):
            client.query("SELECT Id FROM Account")

        assert session.request.call_args_list[1][0][1] == next_url

    def test_next_records_url_on_another_host_is_not_followed(self):
        """別ホストの nextRecordsUrl へアクセストークンを送らない。

        nextRecordsUrl はレスポンス本文の値なので、書かれたホストをそのまま
        信用すると Bearer トークンを外部へ渡すことになる。
        """
        page1 = _response(
            json_body={
                "records": [],
                "done": False,
                "nextRecordsUrl": f"https://attacker.example.com{DATA_PREFIX}/query/01g000-2000",
            }
        )
        page2 = _response(json_body={"records": [], "done": True})

        with _salesforce([page1, page2]) as (client, session, _):
            client.query("SELECT Id FROM Account")

        second_url = session.request.call_args_list[1][0][1]
        assert second_url.startswith(INSTANCE_URL), "ホストは instance_url に固定する"
        assert "attacker.example.com" not in second_url

    def test_query_string_survives_url_normalization(self):
        """SOQL を載せたクエリ文字列が URL の組み立てで落ちない。"""
        with _salesforce([_response(json_body={"records": [], "done": True})]) as (
            client,
            session,
            _,
        ):
            client.query("SELECT Id FROM Account")
        assert "?q=SELECT%20Id%20FROM%20Account" in session.request.call_args[0][1]

    def test_counts_calls_per_component(self):
        """呼び出しは component ごとに数えられる。"""
        with _salesforce([_response(json_body={"records": [], "done": True})]) as (client, _, _):
            client.query("SELECT Id FROM Account")
            summary = client.metrics
        assert summary.component_stats()["query"].calls == 1

    def test_api_usage_comes_from_response_header(self):
        """Sforce-Limit-Info から組織の API 消費量を取り込む。"""
        response = _response(
            json_body={"records": [], "done": True},
            headers={"Content-Type": "application/json", "Sforce-Limit-Info": "api-usage=42/15000"},
        )
        with _salesforce([response]) as (client, _, _):
            client.query("SELECT Id FROM Account")
        assert client.metrics.api_usage.used == 42
        assert client.metrics.api_usage.limit == 15000

    def test_query_csv_saves_the_query_result(self, tmp_path):
        """query_csv() は query() と同じ結果をそのまま CSV へ保存する。"""
        response = _response(json_body={"records": [{"Id": "1", "Name": "Acme"}], "done": True})
        path = tmp_path / "result.csv"
        with _salesforce([response]) as (client, _, _):
            returned_path = client.query_csv("SELECT Id, Name FROM Account", path)
        assert returned_path == path
        with CSV(path, read_only=True) as csv_file:
            assert csv_file.read() == [{"Id": "1", "Name": "Acme"}]


class TestSalesforceQueryFlatten:
    """``query_rows()`` / ``query()`` の参照項目（入れ子）の平坦化を検証する。

    応答の参照項目は入れ子で返るため、平らにして返さないと
    ``bulk_query()``（``Owner.Name`` の列になる）と列の形が合わない。
    """

    def test_flattens_nested_reference_and_drops_attributes(self):
        """2 段の入れ子も "Owner.Manager.Name" の形にし、attributes は落とす。"""
        response = _response(
            json_body={
                "records": [
                    {
                        "attributes": {"type": "Account", "url": "/services/data/v67.0/x/001"},
                        "Id": "001",
                        "Owner": {
                            "attributes": {"type": "User", "url": "/services/data/v67.0/x/005"},
                            "Name": "山田",
                            "Manager": {
                                "attributes": {"type": "User", "url": "/services/data/v67.0/x/005"},
                                "Name": "佐藤",
                            },
                        },
                    }
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            records = list(
                client.query_rows("SELECT Id, Owner.Name, Owner.Manager.Name FROM Account")
            )

        assert records == [{"Id": "001", "Owner.Name": "山田", "Owner.Manager.Name": "佐藤"}]

    def test_null_value_becomes_empty_string(self):
        """値が null の項目は空文字にする（bulk_query() と同じ）。"""
        response = _response(
            json_body={"records": [{"Id": "001", "Name": None, "Amount": None}], "done": True}
        )
        with _salesforce([response]) as (client, _, _):
            records = list(client.query_rows("SELECT Id, Name, Amount FROM Account"))

        assert records == [{"Id": "001", "Name": "", "Amount": ""}]

    def test_null_reference_makes_no_key(self):
        """参照項目が null のときは、そのレコードではキーを作らない。"""
        response = _response(json_body={"records": [{"Id": "001", "Owner": None}], "done": True})
        with _salesforce([response]) as (client, _, _):
            records = list(client.query_rows("SELECT Id, Owner.Name FROM Account"))

        assert records == [{"Id": "001"}]

    def test_query_columns_are_union_of_all_records(self):
        """1 件目の参照項目が null でも、2 件目の "Owner.Name" が列に出る（1 件目は空文字）。"""
        response = _response(
            json_body={
                "records": [
                    {"Id": "001", "Owner": None},
                    {
                        "Id": "002",
                        "Owner": {
                            "attributes": {"type": "User", "url": "/services/data/v67.0/x/005"},
                            "Name": "佐藤",
                        },
                    },
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            table = client.query("SELECT Id, Owner.Name FROM Account")

        assert table.columns == ["Id", "Owner.Name"]
        assert table.to_rows() == [
            {"Id": "001", "Owner.Name": ""},
            {"Id": "002", "Owner.Name": "佐藤"},
        ]

    def test_reference_null_in_every_record_makes_no_column(self):
        """全レコードで参照項目が null のときは、その列が出ない。"""
        response = _response(
            json_body={
                "records": [{"Id": "001", "Owner": None}, {"Id": "002", "Owner": None}],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            table = client.query("SELECT Id, Owner.Name FROM Account")

        assert table.columns == ["Id"]
        assert table.to_rows() == [{"Id": "001"}, {"Id": "002"}]

    def test_number_and_boolean_values_keep_their_type(self):
        """数値・真偽値は文字列にせず、そのままの型で返す。"""
        response = _response(
            json_body={"records": [{"Id": "001", "Amount": 100, "IsWon": True}], "done": True}
        )
        with _salesforce([response]) as (client, _, _):
            records = list(client.query_rows("SELECT Id, Amount, IsWon FROM Opportunity"))

        assert records == [{"Id": "001", "Amount": 100, "IsWon": True}]

    def test_zero_records_returns_table_without_columns(self):
        """0 件のときは列が空の Table を返す。"""
        response = _response(json_body={"records": [], "done": True})
        with _salesforce([response]) as (client, _, _):
            table = client.query("SELECT Id, Owner.Name FROM Account")

        assert table.columns == []
        assert table.to_rows() == []


class TestSalesforceSubquery:
    """子リレーションの副問い合わせが「子 1 件 = 1 行」に展開されることを検証する。

    レポートの明細と同じ形になること（親の項目は子の行ごとに繰り返され、
    列名は ``Contacts.LastName`` のように ``リレーション名.項目名``）。
    """

    def test_expands_child_records_into_one_row_each(self):
        """子が 2 件の親は 2 行になり、親の項目は子ごとに繰り返される。"""
        response = _response(
            json_body={
                "records": [
                    {
                        "attributes": {"type": "Account"},
                        "Id": "001",
                        "Name": "A社",
                        "Contacts": {
                            "totalSize": 2,
                            "done": True,
                            "records": [
                                {
                                    "attributes": {"type": "Contact"},
                                    "LastName": "山田",
                                    "Email": "y@a.jp",
                                },
                                {
                                    "attributes": {"type": "Contact"},
                                    "LastName": "佐藤",
                                    "Email": "s@a.jp",
                                },
                            ],
                        },
                    }
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            records = list(
                client.query_rows(
                    "SELECT Id, Name, (SELECT LastName, Email FROM Contacts) FROM Account"
                )
            )

        assert records == [
            {"Id": "001", "Name": "A社", "Contacts.LastName": "山田", "Contacts.Email": "y@a.jp"},
            {"Id": "001", "Name": "A社", "Contacts.LastName": "佐藤", "Contacts.Email": "s@a.jp"},
        ]

    def test_parent_without_children_keeps_one_row(self):
        """子が 0 件（null / records が空）の親は、親の項目だけで 1 行残る。"""
        response = _response(
            json_body={
                "records": [
                    {"Id": "002", "Name": "B社", "Contacts": None},
                    {
                        "Id": "003",
                        "Name": "C社",
                        "Contacts": {"totalSize": 0, "done": True, "records": []},
                    },
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            records = list(
                client.query_rows("SELECT Id, Name, (SELECT LastName FROM Contacts) FROM Account")
            )

        assert records == [{"Id": "002", "Name": "B社"}, {"Id": "003", "Name": "C社"}]

    def test_null_child_with_lowercase_soql_relation_makes_no_key(self):
        """SOQL のリレーション名が小文字でも、null の子にはキーを作らない。"""
        response = _response(
            json_body={
                "records": [
                    {"Id": "001", "Name": "A社", "Contacts": None},
                    {"Id": "002", "Name": "B社", "Contacts": None},
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            records = list(
                client.query_rows("SELECT Id, Name, (SELECT LastName FROM contacts) FROM Account")
            )

        assert records == [{"Id": "001", "Name": "A社"}, {"Id": "002", "Name": "B社"}]

    def test_follows_child_next_records_url(self):
        """子の続きのページ（nextRecordsUrl）を取って、子の全件を展開する。"""
        page1 = _response(
            json_body={
                "records": [
                    {
                        "Id": "001",
                        "Name": "A社",
                        "Contacts": {
                            "totalSize": 2,
                            "done": False,
                            "nextRecordsUrl": f"{DATA_PREFIX}/query/01g000-2000",
                            "records": [{"Id": "003", "LastName": "山田"}],
                        },
                    }
                ],
                "done": True,
            }
        )
        page2 = _response(json_body={"records": [{"Id": "004", "LastName": "佐藤"}], "done": True})

        with _salesforce([page1, page2]) as (client, session, _):
            records = list(
                client.query_rows("SELECT Id, (SELECT Id, LastName FROM Contacts) FROM Account")
            )

        assert records == [
            {"Id": "001", "Name": "A社", "Contacts.Id": "003", "Contacts.LastName": "山田"},
            {"Id": "001", "Name": "A社", "Contacts.Id": "004", "Contacts.LastName": "佐藤"},
        ]
        second_url = session.request.call_args_list[1][0][1]
        assert second_url == f"{INSTANCE_URL}{DATA_PREFIX}/query/01g000-2000"

    def test_flattens_reference_inside_child_and_skips_null_reference(self):
        """子の中の参照項目は平らになり、null の参照はキーを作らない。"""
        response = _response(
            json_body={
                "records": [
                    {
                        "Id": "001",
                        "Contacts": {
                            "totalSize": 2,
                            "done": True,
                            "records": [
                                {
                                    "Id": "003",
                                    "LastName": "山田",
                                    "Owner": {"attributes": {"type": "User"}, "Name": "鈴木"},
                                },
                                {"Id": "004", "LastName": "佐藤", "Owner": None},
                            ],
                        },
                    }
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            records = list(
                client.query_rows(
                    "SELECT Id, (SELECT Id, LastName, Owner.Name FROM Contacts) FROM Account"
                )
            )

        assert records == [
            {
                "Id": "001",
                "Contacts.Id": "003",
                "Contacts.LastName": "山田",
                "Contacts.Owner.Name": "鈴木",
            },
            {"Id": "001", "Contacts.Id": "004", "Contacts.LastName": "佐藤"},
        ]

    def test_two_subqueries_raise_before_any_request(self):
        """副問い合わせが 2 つあると、通信前に SalesforceError で止まる。"""
        soql = (
            "SELECT Id, (SELECT LastName FROM Contacts), "
            "(SELECT Name FROM Opportunities) FROM Account"
        )
        with (
            _salesforce([]) as (client, session, _),
            pytest.raises(SalesforceError, match="副問い合わせ") as excinfo,
        ):
            list(client.query_rows(soql))

        assert "対処:" in str(excinfo.value)
        assert session.request.call_count == 0, "通信する前に止める"

    def test_subquery_owner_name_does_not_change_parent_owner(self):
        """副問い合わせの "Owner.Name" が、親の "Owner" の null の扱いを変えない。"""
        response = _response(
            json_body={
                "records": [
                    {
                        "Id": "001",
                        "Owner": None,
                        "Contacts": {
                            "totalSize": 1,
                            "done": True,
                            "records": [
                                {"Id": "003", "LastName": "山田", "Owner": {"Name": "鈴木"}},
                            ],
                        },
                    }
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            records = list(
                client.query_rows(
                    "SELECT Id, Owner, (SELECT Id, LastName, Owner.Name FROM Contacts) FROM Account"
                )
            )

        assert records == [
            {
                "Id": "001",
                "Owner": "",
                "Contacts.Id": "003",
                "Contacts.LastName": "山田",
                "Contacts.Owner.Name": "鈴木",
            }
        ]

    def test_query_expands_subquery_into_columns(self):
        """query() も展開された行から列を作る（無いキーは空文字）。"""
        response = _response(
            json_body={
                "records": [
                    {
                        "Id": "001",
                        "Name": "A社",
                        "Contacts": {
                            "totalSize": 1,
                            "done": True,
                            "records": [{"LastName": "山田"}],
                        },
                    },
                    {"Id": "002", "Name": "B社", "Contacts": None},
                ],
                "done": True,
            }
        )
        with _salesforce([response]) as (client, _, _):
            table = client.query("SELECT Id, Name, (SELECT LastName FROM Contacts) FROM Account")

        assert table.columns == ["Id", "Name", "Contacts.LastName"]
        assert table.to_rows() == [
            {"Id": "001", "Name": "A社", "Contacts.LastName": "山田"},
            {"Id": "002", "Name": "B社", "Contacts.LastName": ""},
        ]


class TestSalesforceReauthentication:
    def test_401_triggers_one_retry_with_new_token(self):
        """401 ならトークンを取り直して1回だけやり直す。"""
        unauthorized = _response(401, text="INVALID_SESSION_ID")
        success = _response(json_body={"records": [{"Id": "1"}], "done": True})

        with _salesforce([unauthorized, success]) as (client, session, post):
            records = client.query("SELECT Id FROM Account")

        assert records == [{"Id": "1"}]
        assert session.request.call_count == 2
        assert post.call_count == 2, "初回認証と再認証で2回トークンを取る"
        assert client.metrics.component_stats()["query"].retries == 1

    def test_401_on_last_transient_attempt_is_retried_once(self):
        """一時障害の最終試行で 401 になっても、新トークンで1回再送する。"""
        responses = [
            _response(500, text="Server Error"),
            _response(500, text="Server Error"),
            _response(401, text="INVALID_SESSION_ID"),
            _response(json_body={"records": [{"Id": "1"}], "done": True}),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            patch("comken.toolbox.salesforce.client.time.sleep"),
        ):
            records = client.query("SELECT Id FROM Account")

        assert records == [{"Id": "1"}]
        assert session.request.call_count == 4

    def test_second_401_raises_instead_of_looping(self):
        """2回続けて 401 ならリトライで隠さずエラーにする。"""
        unauthorized = [_response(401, text="INVALID_SESSION_ID") for _ in range(2)]
        with (
            _salesforce(unauthorized) as (client, session, _),
            pytest.raises(SalesforceRequestError, match="HTTP 401"),
        ):
            client.query("SELECT Id FROM Account")
        assert session.request.call_count == 2, "無限にやり直さない"

    def test_api_error_reports_method_and_path(self):
        """API エラーはメソッドとパスを添えて送出する。"""
        with (
            _salesforce([_response(400, text="INVALID_FIELD")]) as (client, _, _),
            pytest.raises(SalesforceRequestError, match=r"(?s)GET.*INVALID_FIELD"),
        ):
            client.query("SELECT Nope FROM Account")

    def test_client_error_is_not_retried(self):
        """4xx はやり直しても直らないので1回で諦める。"""
        with (
            _salesforce([_response(400, text="INVALID_FIELD")]) as (client, session, _),
            pytest.raises(SalesforceRequestError),
        ):
            client.query("SELECT Nope FROM Account")
        assert session.request.call_count == 1


class TestSalesforceTransientFailures:
    def test_server_error_is_retried_and_counted(self):
        """5xx は待って試し直し、リトライとして数える。"""
        responses = [
            _response(500, text="Server Error"),
            _response(json_body={"records": [{"Id": "1"}], "done": True}),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            patch("comken.toolbox.salesforce.client.time.sleep") as sleep,
        ):
            records = client.query("SELECT Id FROM Account")

        assert records == [{"Id": "1"}]
        assert session.request.call_count == 2
        sleep.assert_called_once()
        assert client.metrics.component_stats()["query"].retries == 1

    def test_rate_limit_is_retried(self):
        """429 も一時的な事情として試し直す。"""
        responses = [
            _response(429, text="REQUEST_LIMIT_EXCEEDED"),
            _response(json_body={"records": [], "done": True}),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            patch("comken.toolbox.salesforce.client.time.sleep"),
        ):
            client.query("SELECT Id FROM Account")
        assert session.request.call_count == 2

    def test_retries_are_bounded(self):
        """一時的な失敗が続いても無限には試さず、最後はエラーにする。"""
        responses = [_response(500, text="Server Error") for _ in range(5)]
        with (
            _salesforce(responses) as (client, session, _),
            patch("comken.toolbox.salesforce.client.time.sleep"),
            pytest.raises(SalesforceRequestError, match="HTTP 500"),
        ):
            client.query("SELECT Id FROM Account")
        assert session.request.call_count == 3, "MAX_ATTEMPTS で打ち切る"

    def test_wait_grows_with_each_attempt(self):
        """待ち時間は試行回数に比例して伸ばす。"""
        responses = [_response(500, text="Server Error") for _ in range(3)]
        with (
            _salesforce(responses) as (client, _, _),
            patch("comken.toolbox.salesforce.client.time.sleep") as sleep,
            pytest.raises(SalesforceRequestError),
        ):
            client.query("SELECT Id FROM Account")
        assert [call[0][0] for call in sleep.call_args_list] == [2, 4]


class TestSalesforceCrud:
    def test_insert_returns_new_id(self):
        with _salesforce([_response(json_body={"id": "001xx", "success": True})]) as (
            client,
            session,
            _,
        ):
            record_id = client.insert("Account", {"Name": "取引先"})

        assert record_id == "001xx"
        method, url = session.request.call_args[0][0], session.request.call_args[0][1]
        assert (method, url) == ("POST", f"{INSTANCE_URL}{DATA_PREFIX}/sobjects/Account")

    def test_insert_many_sends_200_per_request_and_keeps_order(self):
        """200 件ずつ送り、Id は入力と同じ順で返す。"""
        records = [{"Name": f"取引先{index}"} for index in range(201)]
        responses = [
            _response(json_body=[{"id": f"A{index}", "success": True} for index in range(200)]),
            _response(json_body=[{"id": "A200", "success": True}]),
        ]
        with _salesforce(responses) as (client, session, _):
            record_ids = client.insert_many("Account", records)

        assert record_ids == [f"A{index}" for index in range(201)]
        assert session.request.call_count == 2
        method, url = session.request.call_args[0][0], session.request.call_args[0][1]
        assert (method, url) == ("POST", f"{INSTANCE_URL}{DATA_PREFIX}/composite/sobjects")
        first_body = session.request.call_args_list[0][1]["json"]
        assert first_body["allOrNone"] is False
        assert len(first_body["records"]) == 200
        assert first_body["records"][0] == {"attributes": {"type": "Account"}, "Name": "取引先0"}

    def test_insert_many_accepts_table(self):
        table = Table(["Name"], [{"Name": "取引先"}])
        with _salesforce([_response(json_body=[{"id": "A0", "success": True}])]) as (
            client,
            session,
            _,
        ):
            assert client.insert_many("Account", table) == ["A0"]

        sent = session.request.call_args[1]["json"]["records"]
        assert sent == [{"attributes": {"type": "Account"}, "Name": "取引先"}]

    def test_insert_many_sends_all_batches_then_reports_failures(self):
        """失敗した行があっても残りの回も送り、最後に失敗した行と作れた Id を例外で渡す。"""
        records = [{"Name": f"取引先{index}"} for index in range(201)]
        failed = {
            "success": False,
            "errors": [
                {"statusCode": "REQUIRED_FIELD_MISSING", "message": "必須項目", "fields": ["Name"]}
            ],
        }
        first = [{"id": f"A{index}", "success": True} for index in range(200)]
        first[1] = failed
        responses = [
            _response(json_body=first),
            _response(json_body=[{"id": "A200", "success": True}]),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            pytest.raises(
                SalesforceInsertError, match=r"(?s)1 件作れません.*2 件目.*Name"
            ) as caught,
        ):
            client.insert_many("Account", records)

        assert session.request.call_count == 2, "失敗があっても次の回を送る"
        assert caught.value.failures == [(1, "REQUIRED_FIELD_MISSING: 必須項目（項目: Name）")]
        assert caught.value.record_ids[:3] == ["A0", "", "A2"]
        assert caught.value.record_ids[-1] == "A200"

    def test_insert_many_does_not_resend_on_server_error(self):
        """POST の 5xx は作れていることがあるので、送り直さずにエラーにする（二重に作らない）。"""
        responses = [
            _response(503, text="Service Unavailable"),
            _response(json_body=[{"id": "A0", "success": True}]),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            patch("comken.toolbox.salesforce.client.time.sleep"),
            pytest.raises(SalesforceInsertStoppedError, match="HTTP 503") as caught,
        ):
            client.insert_many("Account", [{"Name": "取引先"}])
        assert session.request.call_count == 1
        assert caught.value.maybe_created is True
        assert isinstance(caught.value.__cause__, SalesforceRequestError)
        # 1 回目で止まったので、結果が分かっている行も、送っていない行も無い
        assert str(caught.value).splitlines()[1] == (
            "  1〜1 件目: 作れたか分かりません（送り直す前に Salesforce で確かめてください）"
        )
        assert "送っていません" not in str(caught.value)

    def test_insert_many_failed_reauth_is_not_created(self):
        """401 でトークンを取り直せなかった回は、断られている（作られていない）。"""
        with (
            _salesforce([_response(401, text="Session expired")]) as (client, _, _),
            patch.object(
                client.auth, "request_token", side_effect=SalesforceAuthError(400, "invalid_grant")
            ),
            pytest.raises(SalesforceInsertStoppedError) as caught,
        ):
            client.insert_many("Account", [{"Name": "取引先"}])
        assert caught.value.maybe_created is False
        assert isinstance(caught.value.__cause__, SalesforceAuthError)

    def test_insert_many_stops_with_results_of_earlier_batches(self):
        """途中の回が断られたら止まり、前の回で作れた Id と、止まった位置を渡す。"""
        records = [{"Name": f"取引先{index}"} for index in range(401)]
        first = [{"id": f"A{index}", "success": True} for index in range(200)]
        first[3] = {"success": False, "errors": [{"statusCode": "X", "message": "だめ"}]}
        responses = [
            _response(json_body=first),
            _response(400, json_body=[{"errorCode": "INVALID_FIELD", "message": "項目が無い"}]),
            _response(json_body=[{"id": "B0", "success": True}]),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            pytest.raises(SalesforceInsertStoppedError, match="201〜400 件目") as caught,
        ):
            client.insert_many("Account", records)

        assert session.request.call_count == 2, "止まった回より後ろは送らない"
        error = caught.value
        assert error.record_ids[:4] == ["A0", "A1", "A2", ""]
        assert len(error.record_ids) == 200
        assert [index for index, _ in error.failures] == [3]
        assert (error.stopped_at, error.batch_end) == (200, 400)
        assert "401〜401 件目: 送っていません" in str(error)
        assert error.maybe_created is False, "4xx は作られていない"

    def test_insert_many_resends_on_rate_limit(self):
        """429 は処理の前に断られているので、待って送り直してよい。"""
        responses = [
            _response(429, text="REQUEST_LIMIT_EXCEEDED"),
            _response(json_body=[{"id": "A0", "success": True}]),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            patch("comken.toolbox.salesforce.client.time.sleep"),
        ):
            assert client.insert_many("Account", [{"Name": "取引先"}]) == ["A0"]
        assert session.request.call_count == 2

    def test_insert_many_stops_when_result_count_differs(self):
        """結果の数が合わないと Id を行に当てられないので止める。"""
        with (
            _salesforce([_response(json_body=[{"id": "A0", "success": True}])]) as (client, _, _),
            pytest.raises(SalesforceInsertStoppedError, match="2 件のはずが 1 件") as caught,
        ):
            client.insert_many("Account", [{"Name": "a"}, {"Name": "b"}])
        assert caught.value.maybe_created is True, "どの行が作れたか分からない"

    def test_insert_many_with_no_records_sends_nothing(self):
        with _salesforce([]) as (client, session, _):
            assert client.insert_many("Account", []) == []
            with dry_run():
                assert client.insert_many("Account", []) == []
        session.request.assert_not_called()

    def test_get_strips_attributes(self):
        body = {"Id": "001xx", "Name": "取引先", "attributes": {"type": "Account"}}
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            assert client.get("Account", "001xx") == {"Id": "001xx", "Name": "取引先"}

    def test_upsert_moves_external_id_into_url(self):
        """外部 ID は URL に入れ、本文からは取り除く。"""
        with _salesforce([_response(204)]) as (client, session, _):
            client.upsert("Account", "ExternalId__c", {"ExternalId__c": "A 1", "Name": "取引先"})

        url = session.request.call_args[0][1]
        assert url.endswith("/sobjects/Account/ExternalId__c/A%201"), "値は URL エンコードする"
        assert session.request.call_args[1]["json"] == {"Name": "取引先"}

    def test_upsert_encodes_slash_in_external_id(self):
        """外部 ID のスラッシュを URL のパス区切りとして扱わせない。"""
        with _salesforce([_response(204)]) as (client, session, _):
            client.upsert("Account", "ExternalId__c", {"ExternalId__c": "A/1"})

        assert session.request.call_args[0][1].endswith("/ExternalId__c/A%2F1")

    def test_upsert_without_external_id_raises_specific_error(self):
        """外部 ID 不在は KeyError ではなく利用者向けの個別例外にする。"""
        with (
            _salesforce([]) as (client, session, _),
            pytest.raises(SalesforceError, match="ExternalId__c"),
        ):
            client.upsert("Account", "ExternalId__c", {"Name": "取引先"})
        session.request.assert_not_called()

    def test_delete_sends_delete_request(self):
        with _salesforce([_response(204)]) as (client, session, _):
            client.delete("Account", "001xx")
        assert session.request.call_args[0][0] == "DELETE"

    @pytest.mark.parametrize(
        "operation",
        [
            lambda sf: sf.insert("Account", {"Name": "取引先"}),
            lambda sf: sf.insert_many("Account", [{"Name": "取引先"}]),
            lambda sf: sf.update("Account", "001xx", {"Name": "取引先"}),
            lambda sf: sf.upsert("Account", "ExternalId__c", {"ExternalId__c": "A1"}),
            lambda sf: sf.delete("Account", "001xx"),
        ],
    )
    def test_dry_run_does_not_send_writes(self, operation):
        """dry-run では書き込み系のリクエストを送らない。"""
        with _salesforce([]) as (client, session, _), dry_run():
            operation(client)
        session.request.assert_not_called()

    def test_dry_run_log_has_no_record_values(self, caplog):
        """dry-run のログにレコードの値が出ない（項目名・件数・レコード ID だけ）。"""
        caplog.set_level(logging.INFO)
        data = {"Name": "山田太郎", "Phone": "03-1234-5678"}
        with _salesforce([]) as (client, _session, _), dry_run():
            client.insert("Account", data)
            client.insert_many("Account", [data, data])
            client.update("Account", "001xx", data)
            client.upsert("Account", "ExternalId__c", {"ExternalId__c": "A1", **data})

        lines = [
            record.getMessage() for record in caplog.records if "[DRY-RUN]" in record.getMessage()
        ]
        assert len(lines) == 4
        for line in lines:
            # 値は顧客情報のことがあるので出さない
            assert "山田太郎" not in line
            assert "03-1234-5678" not in line
            assert "A1" not in line
            # 項目名は出ている
            assert "Name" in line
            assert "Phone" in line
        # オブジェクト名・件数・レコード ID・外部 ID 項目名も出ている
        assert all("Account" in line for line in lines)
        assert "2 件 insert" in lines[1]
        assert "001xx" in lines[2]
        assert "ExternalId__c" in lines[3]

    def test_debug_log_shows_sent_soql_and_values(self, caplog):
        """送った SOQL（読める形）と、送った値が DEBUG に出る。INFO には出ない。"""
        caplog.set_level(logging.DEBUG, logger="comken.toolbox.salesforce.client")
        soql = "SELECT Id FROM Account WHERE Name LIKE '%山田%'"
        with _salesforce([_response(json_body={"records": [], "done": True}), _response(204)]) as (
            client,
            _session,
            _,
        ):
            client.query(soql)
            client.update("Account", "001xx", {"Name": "山田太郎"})

        sent = [
            record for record in caplog.records if "Salesforce へ送ります" in record.getMessage()
        ]
        assert len(sent) == 2
        assert all(record.levelno == logging.DEBUG for record in sent)
        assert soql in sent[0].getMessage()
        assert "PATCH" in sent[1].getMessage()
        assert "山田太郎" in sent[1].getMessage()

    def test_dry_run_debug_log_shows_unsent_values(self, caplog):
        """dry-run で送らなかった値は、DEBUG のときだけ出る。"""
        caplog.set_level(logging.DEBUG, logger="comken.toolbox.salesforce.client")
        data = {"Name": "山田太郎"}
        with _salesforce([]) as (client, _session, _), dry_run():
            client.insert("Account", data)
            client.insert_many("Account", [data, {"Name": "鈴木花子"}])
            client.update("Account", "001xx", data)
            client.upsert("Account", "ExternalId__c", {"ExternalId__c": "A1", **data})

        unsent = [record for record in caplog.records if "送らなかった中身" in record.getMessage()]
        assert len(unsent) == 4
        assert all(record.levelno == logging.DEBUG for record in unsent)
        assert all("山田太郎" in record.getMessage() for record in unsent)
        assert "鈴木花子" in unsent[1].getMessage()
        assert "A1" in unsent[3].getMessage()

    def test_dry_run_still_allows_reads(self):
        """dry-run でも読み取りは通常どおり実行する。"""
        with (
            _salesforce([_response(json_body={"records": [{"Id": "1"}], "done": True})]) as (
                client,
                session,
                _,
            ),
            dry_run(),
        ):
            assert client.query("SELECT Id FROM Account") == [{"Id": "1"}]
        session.request.assert_called_once()


def _report_body(rows, all_data=True, report_format="TABULAR"):
    return {
        "allData": all_data,
        "reportMetadata": {"reportFormat": report_format, "detailColumns": ["NAME", "AMOUNT"]},
        "reportExtendedMetadata": {
            "detailColumnInfo": {"NAME": {"label": "名前"}, "AMOUNT": {"label": "金額"}}
        },
        "factMap": {
            "T!T": {
                "rows": [
                    {"dataCells": [{"label": name}, {"label": amount}]} for name, amount in rows
                ]
            }
        },
    }


class TestReportApi:
    def test_returns_rows_keyed_by_display_label(self):
        """列は表示名をキーにして返す。"""
        body = _report_body([("A社", "1,000"), ("B社", "2,000")])
        with _salesforce([_response(json_body=body)]) as (client, session, _):
            rows = client.report.get("00O000000000001")

        assert rows == [{"名前": "A社", "金額": "1,000"}, {"名前": "B社", "金額": "2,000"}]
        url = session.request.call_args[0][1]
        assert url == (
            f"{INSTANCE_URL}{DATA_PREFIX}/analytics/reports/00O000000000001?includeDetails=true"
        )

    def test_run_csv_saves_the_report_result(self, tmp_path):
        """run_csv() は get() と同じ結果をそのまま CSV へ保存する。"""
        body = _report_body([("A社", "1000")])
        path = tmp_path / "report.csv"
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            returned_path = client.report.run_csv("00O000000000001", path)
        assert returned_path == path
        with CSV(path, read_only=True) as csv_file:
            assert csv_file.read() == [{"名前": "A社", "金額": "1000"}]

    def test_filters_are_posted_as_report_filters(self):
        filters = [{"column": "CREATED_DATE", "operator": "greaterThan", "value": "2026-01-01"}]
        with _salesforce([_response(json_body=_report_body([]))]) as (client, session, _):
            client.report.get("00O000000000001", filters=filters)

        assert session.request.call_args[0][0] == "POST"
        expected_body = {
            "reportMetadata": {"reportFilters": filters},
            "includeDetails": True,
        }
        assert session.request.call_args[1]["json"] == expected_body
        assert "includeDetails=true" in session.request.call_args[0][1], (
            "URL 側にも付けて二重に守る"
        )

    def test_truncated_report_raises_by_default(self):
        """2000 行で切り捨てられたら既定では例外で止める。"""
        body = _report_body([("A社", "1")], all_data=False)
        with (
            _salesforce([_response(json_body=body)]) as (client, _, _),
            pytest.raises(SalesforceReportTruncatedError, match=r"(?s)2000 行.*SOQL"),
        ):
            client.report.get("00O000000000001")

    def test_truncated_report_is_recorded_in_metrics(self):
        """切り捨ては、続行した場合でも計測に残す。"""
        body = _report_body([("A社", "1")], all_data=False)
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            rows = client.report.get("00O000000000001", allow_truncated=True)

        assert rows == [{"名前": "A社", "金額": "1"}]
        assert client.metrics.truncated_reports == ["00O000000000001"]

    def test_summary_report_is_rejected_explicitly(self):
        """SUMMARY は明細行として取りに行く。詳細は ``TestReportSummary`` を参照。

        薄い確認（SUMMARY の ``report.get()`` が ``Table`` を返せる・入口として
        列を持つ）のため、``_report_body`` ではなく ``_summary_body_one_level``
        を使って実物の Analytics API の形を作る。
        """
        body = _summary_body_one_level(
            "TYPE",
            "種別",
            [("0", "種別A", [("A1", "1")])],
        )
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            table = client.report.get("00O000000000001")

        assert table.columns == ["種別", "名前", "金額"]

    def test_missing_label_falls_back_to_internal_name(self):
        """表示名が取れない列は内部名をキーにする。"""
        body = _report_body([("A社", "1")])
        body["reportExtendedMetadata"]["detailColumnInfo"] = {}
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            assert client.report.get("00O000000000001") == [{"NAME": "A社", "AMOUNT": "1"}]

    def test_async_run_polls_until_success(self):
        """非同期実行は完了までポーリングして結果を返す。"""
        started = _response(json_body={"id": "0LG000000000001"})
        done = _response(json_body={**_report_body([("A社", "1")]), "status": "Success"})
        with _salesforce([started, done]) as (client, session, _):
            rows = client.report.run_async("00O000000000001")

        assert rows == [{"名前": "A社", "金額": "1"}]
        assert session.request.call_args_list[0][0][0] == "POST"
        assert session.request.call_args_list[1][0][0] == "GET"

    def test_async_run_error_raises_execution_error(self):
        """非同期実行の失敗をレポート形式エラーと混同しない。"""
        started = _response(json_body={"id": "0LG000000000001"})
        failed = _response(json_body={"status": "Error", "message": "権限がありません"})
        with (
            _salesforce([started, failed]) as (client, _, _),
            pytest.raises(SalesforceError, match="権限がありません"),
        ):
            client.report.run_async("00O000000000001")

    def test_describe_calls_describe_endpoint(self):
        """describe は /analytics/reports/{id}/describe を GET で叩く。"""
        body = _report_body([])
        with _salesforce([_response(json_body=body)]) as (client, session, _):
            client.report.describe("00O000000000001")

        method, url = session.request.call_args[0]
        assert method == "GET"
        assert url == f"{INSTANCE_URL}{DATA_PREFIX}/analytics/reports/00O000000000001/describe"

    def test_describe_returns_response_unchanged(self):
        """describe はレスポンス dict をそのまま返す（run() のように [{}] に畳まない）。"""
        body = _report_body([])
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            described = client.report.describe("00O000000000001")

        assert described is body

    def test_describe_returns_empty_dict_when_response_is_not_dict(self):
        """describe は dict 以外のレスポンスを空 dict に丸める（_parse と同じ考え方）。"""
        with _salesforce([_response(json_body=["not", "a", "dict"])]) as (client, _, _):
            assert client.report.describe("00O000000000001") == {}

    def test_get_keeps_labels_for_zero_hit_report(self):
        """0 件ヒットのレポートでも ``get()`` は ``detailColumns`` から列を作る。

        ``rows[0]`` からの推測ではなく ``detailColumns`` / ``detailColumnInfo``
        を使うため、ヒット件数 0 でも列情報が落ちない。
        """
        body = _report_body([])
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            table = client.report.get("00O000000000001")

        assert table.columns == ["名前", "金額"]


def _summary_body_one_level(
    down_name: str,
    down_label: str,
    leaf_groups: list[tuple[str, str, list[tuple[str, ...]]]],
    *,
    detail_columns: tuple[str, ...] = ("NAME", "AMOUNT"),
    detail_column_labels: tuple[str, ...] = ("名前", "金額"),
    all_data: bool = True,
) -> dict:
    """SUMMARY 1 段のレポートレスポンスを組み立てるテスト用ヘルパー。

    ``leaf_groups`` は ``[(行リーフのkey, グループの表示値, [(行 cells), ...]), ...]``。
    API の実物どおり ``reportMetadata.groupingsDown`` は**段ごとの定義の list**
    （``name``/``sortOrder``/``dateGranularity`` のみ）として返し、木自体は
    ``data["groupingsDown"]["groupings"]`` の下に置く。
    """
    tree_groupings = [
        {
            "key": key,
            "value": value,
            "label": value,
            "groupings": [],
        }
        for key, value, _ in leaf_groups
    ]
    return {
        "allData": all_data,
        "reportMetadata": {
            "reportFormat": "SUMMARY",
            "detailColumns": list(detail_columns),
            "groupingsDown": [{"name": down_name, "sortOrder": "Asc", "dateGranularity": "None"}],
            "groupingsAcross": [],
        },
        "reportExtendedMetadata": {
            "detailColumnInfo": {
                column: {"label": label}
                for column, label in zip(detail_columns, detail_column_labels, strict=True)
            },
            "groupingColumnInfo": {down_name: {"label": down_label}},
        },
        "groupingsDown": {"groupings": tree_groupings},
        "groupingsAcross": {"groupings": []},
        "factMap": {
            f"{key}!T": {"rows": [{"dataCells": [{"label": v} for v in row]} for row in rows_list]}
            for key, _, rows_list in leaf_groups
        },
    }


def _summary_body_two_level(
    down_names: tuple[str, str],
    down_labels: tuple[str, str],
    tree: list[dict],
    leaf_facts: dict[str, list[tuple[str, ...]]],
    *,
    detail_columns: tuple[str, ...] = ("NAME", "AMOUNT"),
    detail_column_labels: tuple[str, ...] = ("名前", "金額"),
    all_data: bool = True,
    include_intermediate_rows: list[tuple[str, list[tuple[str, ...]]]] | None = None,
) -> dict:
    """SUMMARY 2 段（入れ子）のレポートレスポンスを組み立てる。

    ``tree`` は ``groupingsDown["groupings"]`` の中身の入れ子ツリー
    （``key`` / ``value`` / ``label`` / ``groupings`` のみ。``name`` は**付けない** —
    実物の API では木のノードに ``name`` が来ない）。
    段の定義は ``reportMetadata.groupingsDown``（list）に ``name`` だけ並べる。

    ``leaf_facts`` は ``{リーフキー: [(行 cells), ...]}`` で ``{key}!T`` の
    ``factMap`` 行に展開する。``include_intermediate_rows`` を渡すと、
    中間の段（``T`` で終わるキー）の ``rows`` もモックに混ぜる。
    ライブラリ側は中間段を無視して、リーフだけから明細を取ることを確認する。
    """
    tree_groupings: list[dict] = [
        {
            "key": node["key"],
            "value": node["value"],
            "label": node["value"],
            "groupings": [
                {
                    "key": f"{node['key']}_{child['key']}",
                    "value": child["value"],
                    "label": child["value"],
                    "groupings": [],
                }
                for child in node["groupings"]
            ],
        }
        for node in tree
    ]
    fact_map: dict[str, dict] = {
        f"{key}!T": {"rows": [{"dataCells": [{"label": v} for v in row]} for row in rows_list]}
        for key, rows_list in leaf_facts.items()
    }
    if include_intermediate_rows:
        for key, rows_list in include_intermediate_rows:
            fact_map[f"{key}!T"] = {
                "rows": [{"dataCells": [{"label": v} for v in row]} for row in rows_list]
            }
    return {
        "allData": all_data,
        "reportMetadata": {
            "reportFormat": "SUMMARY",
            "detailColumns": list(detail_columns),
            "groupingsDown": [
                {"name": down_names[0], "sortOrder": "Asc", "dateGranularity": "None"},
                {"name": down_names[1], "sortOrder": "Asc", "dateGranularity": "None"},
            ],
            "groupingsAcross": [],
        },
        "reportExtendedMetadata": {
            "detailColumnInfo": {
                column: {"label": label}
                for column, label in zip(detail_columns, detail_column_labels, strict=True)
            },
            "groupingColumnInfo": {
                down_names[0]: {"label": down_labels[0], "groupingLevel": 0},
                down_names[1]: {"label": down_labels[1], "groupingLevel": 1},
            },
        },
        "groupingsDown": {"groupings": tree_groupings},
        "groupingsAcross": {"groupings": []},
        "factMap": fact_map,
    }


def _matrix_body(
    down_name: str,
    down_label: str,
    down_tree: list[dict],
    across_name: str,
    across_label: str,
    across_tree: list[dict],
    leaf_facts: dict[tuple[str, str], list[tuple[str, ...]]],
    *,
    down_child_name: str | None = None,
    down_child_label: str | None = None,
    detail_columns: tuple[str, ...] = ("NAME", "AMOUNT"),
    detail_column_labels: tuple[str, ...] = ("名前", "金額"),
    all_data: bool = True,
) -> dict:
    """MATRIX（行グループ × 列グループ）のレポートレスポンスを組み立てる。

    行・列のツリーは ``key`` / ``value`` / ``label`` / ``groupings``（``name`` 無し）。
    段の定義は ``reportMetadata.groupingsDown``（list）と ``groupingsAcross``
    （list）に ``name`` だけ並べる。``down_child_name`` / ``down_child_label`` を
    指定すると、行 2 段目（子）の定義も ``groupingsDown`` list に足し、
    ``groupingColumnInfo`` にもエントリを足す。
    """
    down_tree_groupings: list[dict] = []
    down_definitions: list[dict] = [
        {"name": down_name, "sortOrder": "Asc", "dateGranularity": "None"}
    ]
    if down_child_name is not None:
        down_definitions.append(
            {"name": down_child_name, "sortOrder": "Asc", "dateGranularity": "None"}
        )
    for node in down_tree:
        children = node.get("groupings") or []
        down_tree_groupings.append(
            {
                "key": node["key"],
                "value": node["value"],
                "label": node["value"],
                "groupings": [
                    {
                        "key": f"{node['key']}_{child['key']}",
                        "value": child["value"],
                        "label": child["value"],
                        "groupings": [],
                    }
                    for child in children
                ]
                if children
                else [],
            }
        )

    across_tree_groupings: list[dict] = [
        {
            "key": node["key"],
            "value": node["value"],
            "label": node["value"],
            "groupings": [],
        }
        for node in across_tree
    ]

    fact_map = {
        f"{row_key}!{col_key}": {
            "rows": [{"dataCells": [{"label": v} for v in row]} for row in rows_list]
        }
        for (row_key, col_key), rows_list in leaf_facts.items()
    }
    grouping_column_info: dict[str, dict] = {
        down_name: {"label": down_label},
        across_name: {"label": across_label},
    }
    if down_child_name is not None and down_child_label is not None:
        grouping_column_info[down_child_name] = {"label": down_child_label}
    return {
        "allData": all_data,
        "reportMetadata": {
            "reportFormat": "MATRIX",
            "detailColumns": list(detail_columns),
            "groupingsDown": down_definitions,
            "groupingsAcross": [
                {"name": across_name, "sortOrder": "Asc", "dateGranularity": "None"}
            ],
        },
        "reportExtendedMetadata": {
            "detailColumnInfo": {
                column: {"label": label}
                for column, label in zip(detail_columns, detail_column_labels, strict=True)
            },
            "groupingColumnInfo": grouping_column_info,
        },
        "groupingsDown": {"groupings": down_tree_groupings},
        "groupingsAcross": {"groupings": across_tree_groupings},
        "factMap": fact_map,
    }


class TestReportSummary:
    """SUMMARY のレポートは ``includeDetails=true`` で取り、各リーフの ``rows`` を
    1 枚の ``Table`` に並べる。合計・小計（``T!T`` や中間の ``{key}!T``）は
    集計セルとして捨てる（明細の行だけ返すため）。
    """

    def test_one_level_grouping_returns_detail_rows_with_group_label(self):
        """SUMMARY 1 段（2 グループ、各 2 行）が、グループのラベル付きで並ぶ。"""
        body = _summary_body_one_level(
            "TYPE",
            "種別",
            [
                ("0", "種別A", [("A1", "100"), ("A2", "200")]),
                ("1", "種別B", [("B1", "300"), ("B2", "400")]),
            ],
        )
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            rows = client.report.get("00O000000000001").to_rows()

        assert rows == [
            {"種別": "種別A", "名前": "A1", "金額": "100"},
            {"種別": "種別A", "名前": "A2", "金額": "200"},
            {"種別": "種別B", "名前": "B1", "金額": "300"},
            {"種別": "種別B", "名前": "B2", "金額": "400"},
        ]

    def test_nested_grouping_walks_depth_first_and_skips_intermediate_rows(self):
        """2 段 SUMMARY は深さ優先で歩かれ、中間の ``rows`` は二重に数えない。

        実機の Analytics API の形に ``ACCOUNT_NAME`` → ``STAGE_NAME`` の 2 段を
        当てはめて、列メタが ``reportMetadata.groupingsDown``（list）に来る
        ケースを通す。木のノードは ``name`` を持たない（API 実物のとおり）。
        """
        # 行グループ: A社→Prospecting/Qualification、B社（1 段のみ）。
        # 1 段のみで止まっている B 社の枝は段数より浅く、2 段目の列が空文字で
        # 埋まることも同時に確かめる（``test_branch_shorter_than_definitions``）。
        tree = [
            {
                "key": "0",
                "value": "A社",
                "groupings": [
                    {"key": "0", "value": "Prospecting"},
                    {"key": "1", "value": "Qualification"},
                ],
            },
            {
                "key": "1",
                "value": "B社",
                "groupings": [
                    {"key": "0", "value": "Prospecting"},
                ],
            },
        ]
        leaf_facts = {
            "0_0": [("A1-Oppo-1", "10"), ("A1-Oppo-2", "20")],
            "0_1": [("A1-Qual-1", "30")],
            "1_0": [("B1-Oppo-1", "40")],
        }
        # 中間段 "0!T" と合計 "T!T" に rows を入れても、無視されることを確認
        body = _summary_body_two_level(
            ("ACCOUNT_NAME", "STAGE_NAME"),
            ("取引先名", "フェーズ"),
            tree,
            leaf_facts,
            include_intermediate_rows=[
                ("0", [("集計A社", "999")]),
                ("T", [("総計", "9999")]),
            ],
        )
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            rows = client.report.get("00O000000000001").to_rows()

        assert rows == [
            {"取引先名": "A社", "フェーズ": "Prospecting", "名前": "A1-Oppo-1", "金額": "10"},
            {"取引先名": "A社", "フェーズ": "Prospecting", "名前": "A1-Oppo-2", "金額": "20"},
            {"取引先名": "A社", "フェーズ": "Qualification", "名前": "A1-Qual-1", "金額": "30"},
            {"取引先名": "B社", "フェーズ": "Prospecting", "名前": "B1-Oppo-1", "金額": "40"},
        ]

    def test_zero_rows_returns_table_with_grouping_and_detail_columns(self):
        """0 件の SUMMARY でも、列（グループ列 + 明細列）が残る。"""
        body = _summary_body_one_level(
            "TYPE",
            "種別",
            [
                ("0", "種別A", []),
                ("1", "種別B", []),
            ],
        )
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            table = client.report.get("00O000000000001")

        assert table.columns == ["種別", "名前", "金額"]
        assert table.to_rows() == []

    def test_truncated_raises_by_default_and_warns_with_allow_truncated(self):
        """SUMMARY でも 2000 行の上限は同じ（既定で例外、allow_truncated=True で警告）。"""
        truncated = _summary_body_one_level(
            "TYPE",
            "種別",
            [("0", "種別A", [("A1", "1")])],
            all_data=False,
        )
        with (
            _salesforce([_response(json_body=truncated)]) as (client, _, _),
            pytest.raises(SalesforceReportTruncatedError, match=r"(?s)2000 行.*SOQL"),
        ):
            client.report.get("00O000000000001")

        truncated_again = _summary_body_one_level(
            "TYPE",
            "種別",
            [("0", "種別A", [("A1", "1")])],
            all_data=False,
        )
        with _salesforce([_response(json_body=truncated_again)]) as (client, _, _):
            rows = client.report.get("00O000000000001", allow_truncated=True)

        assert rows.to_rows() == [{"種別": "種別A", "名前": "A1", "金額": "1"}]
        assert client.metrics.truncated_reports == ["00O000000000001"]

    def test_without_detail_columns_raises_salesforce_error(self):
        """明細の列が無い SUMMARY は「明細の列が無いレポート」で止める。"""
        body = _summary_body_one_level(
            "TYPE",
            "種別",
            [("0", "種別A", [("A1", "100")])],
            detail_columns=(),
            detail_column_labels=(),
        )
        with (
            _salesforce([_response(json_body=body)]) as (client, _, _),
            pytest.raises(SalesforceError, match=r"(?s)明細の列が無い"),
        ):
            client.report.get("00O000000000001")

    def test_async_run_polls_with_include_details_and_parses_summary(self):
        """非同期実行でも ``includeDetails`` を付け、SUMMARY を取れる。"""
        started = _response(json_body={"id": "0LG000000000001"})
        body = _summary_body_one_level(
            "TYPE",
            "種別",
            [("0", "種別A", [("A1", "1")])],
        )
        body_with_status = {**body, "status": "Success"}
        with _salesforce([started, _response(json_body=body_with_status)]) as (
            client,
            session,
            _,
        ):
            rows = client.report.run_async("00O000000000001")

        assert rows.to_rows() == [{"種別": "種別A", "名前": "A1", "金額": "1"}]
        # インスタンス POST と status GET の両方に includeDetails が乗る
        post_call = session.request.call_args_list[0]
        assert post_call[1]["json"]["includeDetails"] is True
        get_call = session.request.call_args_list[1]
        assert "includeDetails=true" in get_call[0][1]

    def test_summary_top_level_groupings_across_is_an_empty_groupings_dict(self):
        """SUMMARY では一番上の ``groupingsAcross`` が ``{"groupings": []}`` で来る
        （実機の Analytics API のとおり）。パースで落ちないことと、列グループが
        付かないことを確認する。
        """
        body = _summary_body_one_level(
            "TYPE",
            "種別",
            [
                ("0", "種別A", [("A1", "10")]),
                ("1", "種別B", [("B1", "20")]),
            ],
        )
        # ヘルパーが ``{"groupings": []}`` を返す前提なので、念のため確認
        assert body["groupingsAcross"] == {"groupings": []}
        assert body["reportMetadata"]["groupingsAcross"] == []
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            table = client.report.get("00O000000000001")

        assert table.columns == ["種別", "名前", "金額"]
        assert table.to_rows() == [
            {"種別": "種別A", "名前": "A1", "金額": "10"},
            {"種別": "種別B", "名前": "B1", "金額": "20"},
        ]

    def test_branch_shorter_than_definitions_leaves_missing_columns_blank(self):
        """木の枝の深さが段数より浅い（グループの値が空）とき、足りない段の
        列は空文字で埋めて明細行を返す。

        2 段 SUMMARY で、ある枝が 1 段目でリーフになっているケースを再現する
        （Salesforce の実機でも、フィルタでグループの値が無いと起きる）。
        """
        # A社は A1/A2 まで伸びるが、B社は 1 段で止まっている
        tree = [
            {
                "key": "0",
                "value": "種別A",
                "groupings": [
                    {"key": "0", "value": "サブA1"},
                    {"key": "1", "value": "サブA2"},
                ],
            },
            {
                "key": "1",
                "value": "種別B",
                "groupings": [],
            },
        ]
        leaf_facts = {
            "0_0": [("A1-1", "10")],
            "0_1": [("A2-1", "20")],
            # B社は 1 段でリーフ。key は "1" のまま。
            "1": [("B-1", "30")],
        }
        body = _summary_body_two_level(
            ("TYPE", "SUBTYPE"),
            ("種別", "サブ"),
            tree,
            leaf_facts,
        )
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            table = client.report.get("00O000000000001")

        assert table.columns == ["種別", "サブ", "名前", "金額"]
        assert table.to_rows() == [
            {"種別": "種別A", "サブ": "サブA1", "名前": "A1-1", "金額": "10"},
            {"種別": "種別A", "サブ": "サブA2", "名前": "A2-1", "金額": "20"},
            # 1 段で止まる枝は 2 段目の列が空文字
            {"種別": "種別B", "サブ": "", "名前": "B-1", "金額": "30"},
        ]

    @pytest.mark.parametrize(
        "shape_break",
        [
            # ``reportMetadata.groupingsDown`` が list ではなく dict のまま来ている
            # （テストの旧形式と同じ形）
            "metadata_groupings_down_is_dict",
            # 木の ``groupingsDown`` が list で来ている（dict ではない）
            "data_groupings_down_is_list",
            # ``groupingsDown`` 自体が無い
            "data_groupings_down_missing",
        ],
    )
    def test_unexpected_response_shape_raises_salesforce_error(self, shape_break):
        """返り値の形が想定外（dict のはずが list、list のはずが dict など）のとき、
        ``AttributeError`` / ``TypeError`` をそのまま外に出さず、``SalesforceError``
        で「レポートの返り値の形が想定と違います」と止める。

        利用側（ダウンローダー）で ``ComkenError`` として扱えるように、
        ``SalesforceError`` に統一してある。
        """
        base = _summary_body_one_level(
            "TYPE",
            "種別",
            [("0", "種別A", [("A1", "1")])],
        )
        if shape_break == "metadata_groupings_down_is_dict":
            # 旧テストの偽データと同じ形に ``groupingsDown`` を dict 化
            base["reportMetadata"]["groupingsDown"] = {
                "groupings": [
                    {
                        "name": "TYPE",
                        "key": "0",
                        "value": "種別A",
                        "label": "種別A",
                        "groupings": [],
                    }
                ]
            }
            expected_key = "reportMetadata.groupingsDown が list ではない"
        elif shape_break == "data_groupings_down_is_list":
            # 木の ``groupingsDown`` を list 化（dict ではない）
            base["groupingsDown"] = base["groupingsDown"]["groupings"]
            expected_key = "groupingsDown が dict ではない"
        else:
            # ``groupingsDown`` 自体を消す
            base.pop("groupingsDown")
            expected_key = "groupingsDown が無い"

        with (
            _salesforce([_response(json_body=base)]) as (client, _, _),
            pytest.raises(SalesforceError, match=expected_key),
        ):
            client.report.get("00O000000000001")


class TestReportMatrix:
    """MATRIX のレポートは、行方向 × 列方向のリーフを ``{行key}!{列key}`` の
    ``factMap`` から取り、列は「行グループ列 → 列グループ列 → 明細列」の順。
    """

    def test_matrix_one_level_returns_rows_in_row_then_column_order(self):
        """MATRIX（行 1 段 × 列 1 段）の各セルの ``rows`` が、行→列の順で並ぶ。"""
        body = _matrix_body(
            "TYPE",
            "種別",
            [
                {"key": "0", "value": "種別A", "groupings": []},
                {"key": "1", "value": "種別B", "groupings": []},
            ],
            "PERIOD",
            "期",
            [
                {"key": "a", "value": "期1", "groupings": []},
                {"key": "b", "value": "期2", "groupings": []},
            ],
            {
                ("0", "a"): [("A-期1", "10")],
                ("0", "b"): [("A-期2", "20")],
                ("1", "a"): [("B-期1", "30")],
                ("1", "b"): [("B-期2", "40")],
            },
        )
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            table = client.report.get("00O000000000001")

        assert table.columns == ["種別", "期", "名前", "金額"]
        assert table.to_rows() == [
            {"種別": "種別A", "期": "期1", "名前": "A-期1", "金額": "10"},
            {"種別": "種別A", "期": "期2", "名前": "A-期2", "金額": "20"},
            {"種別": "種別B", "期": "期1", "名前": "B-期1", "金額": "30"},
            {"種別": "種別B", "期": "期2", "名前": "B-期2", "金額": "40"},
        ]

    def test_matrix_returns_rows_in_row_then_column_order(self):
        """MATRIX は行方向の順を維持しつつ、各行グループ内で列グループを順に展開。"""
        body = _matrix_body(
            "TYPE",
            "種別",
            [
                {
                    "key": "0",
                    "value": "種別A",
                    "groupings": [
                        {"key": "0", "value": "サブA1"},
                    ],
                },
                {"key": "1", "value": "種別B", "groupings": []},
            ],
            "PERIOD",
            "期",
            [
                {"key": "a", "value": "期1", "groupings": []},
                {"key": "b", "value": "期2", "groupings": []},
            ],
            {
                ("0_0", "a"): [("A1-期1", "10")],
                ("0_0", "b"): [("A1-期2", "20")],
                ("1", "a"): [("B-期1", "30")],
                ("1", "b"): [("B-期2", "40")],
            },
            down_child_name="TYPE_CHILD",
            down_child_label="サブ",
        )
        with _salesforce([_response(json_body=body)]) as (client, _, _):
            table = client.report.get("00O000000000001")

        assert table.columns == ["種別", "サブ", "期", "名前", "金額"]
        rows = table.to_rows()
        assert rows == [
            {"種別": "種別A", "サブ": "サブA1", "期": "期1", "名前": "A1-期1", "金額": "10"},
            {"種別": "種別A", "サブ": "サブA1", "期": "期2", "名前": "A1-期2", "金額": "20"},
            {"種別": "種別B", "サブ": "", "期": "期1", "名前": "B-期1", "金額": "30"},
            {"種別": "種別B", "サブ": "", "期": "期2", "名前": "B-期2", "金額": "40"},
        ]


class TestReportUnknownFormat:
    """対応外形式（MULTI_BLOCK など）は明示的にエラーで止める。"""

    def test_multi_block_report_raises_format_error(self):
        """MULTI_BLOCK（結合レポート）は、無言で空を返さずエラーにする。"""
        body = _report_body([], report_format="MULTI_BLOCK")
        with (
            _salesforce([_response(json_body=body)]) as (client, _, _),
            pytest.raises(SalesforceError, match=r"(?s)MULTI_BLOCK.*SUMMARY"),
        ):
            client.report.get("00O000000000001")

    def test_multi_block_report_raises_specific_format_error_subclass(self):
        """``SalesforceReportFormatError`` は専用の ``SalesforceError`` 子クラス。
        利用側は型で分岐でき、``except SalesforceError`` も後方互換で動く。
        """
        body = _report_body([], report_format="MULTI_BLOCK")
        with (
            _salesforce([_response(json_body=body)]) as (client, _, _),
            pytest.raises(SalesforceReportFormatError) as caught,
        ):
            client.report.get("00O000000000001")
        assert isinstance(caught.value, SalesforceError)
        assert caught.value.report_id == "00O000000000001"
        assert caught.value.report_format == "MULTI_BLOCK"
        assert "MULTI_BLOCK" in str(caught.value)


class TestDescribeObject:
    """``SalesforceBase.describe_object()`` はオブジェクトのメタデータ（項目・
    参照・必須属性など）を API の返す形のまま dict で取り出す。

    ``/sobjects/{object_name}/describe`` を 1 呼び出しごとに叩き、キャッシュは
    しない。結果を再利用したい呼び出し側でキャッシュを持つ（公開側は
    キャッシュを持たない）。
    """

    def test_sends_get_request_to_describe_endpoint(self):
        """``/sobjects/{object_name}/describe`` を GET で呼び、レスポンス dict をそのまま返す。"""
        body = {"fields": [{"name": "Id", "type": "id"}], "label": "Account"}
        with _salesforce([_response(json_body=body)]) as (client, session, _):
            described = client.describe_object("Account")

        assert described is body
        method, url = session.request.call_args[0]
        assert method == "GET"
        assert url == f"{INSTANCE_URL}{DATA_PREFIX}/sobjects/Account/describe"
        # 計測の component は "describe"（query / crud / bulk / report とは別系統）
        assert client.metrics.component_stats()["describe"].calls == 1

    def test_returns_empty_dict_when_response_is_not_dict(self):
        """dict 以外のレスポンスは空 dict に丸める（``describe(report_id)`` と同じ考え方）。"""
        with _salesforce([_response(json_body=["not", "a", "dict"])]) as (client, _, _):
            assert client.describe_object("Account") == {}

    @pytest.mark.parametrize(
        "name",
        [
            "",
            "Account/../x",
            "Acc ount",
            "Account?x=1",
            "Account#fragment",
            "Account%2F..%2Fx",
        ],
    )
    def test_invalid_names_raise_value_error_without_http(self, name):
        """無効な名前は HTTP を呼ぶ前に ValueError。

        URL を壊す文字（``/`` ``?`` ``#`` ``%`` `` `` 等）は HTTP を呼ぶ前に弾く。
        呼び出し側が受け取った名前と、許される例（``Account`` /
        ``Custom__c``）をメッセージに含める。
        """
        with (
            _salesforce([]) as (client, session, _),
            pytest.raises(ValueError) as caught,
        ):
            client.describe_object(name)

        session.request.assert_not_called()
        message = str(caught.value)
        assert repr(name) in message, "渡した名前をそのまま埋め込む"
        assert "Account" in message and "Custom__c" in message, "例を入れる"

    def test_http_error_passes_through_as_salesforce_request_error(self):
        """HTTP エラーは ``request()`` が出す ``SalesforceRequestError`` のまま通す。

        ``SalesforceError`` への変換は挟まない。401 / 403 は
        ``request()`` の元の例外のまま再送出される。
        """
        not_found = _response(404, text="NOT_FOUND")
        with (
            _salesforce([not_found]) as (client, _, _),
            pytest.raises(SalesforceRequestError, match=r"(?s)HTTP 404.*NOT_FOUND"),
        ):
            client.describe_object("Account")

    def test_same_name_called_twice_calls_http_twice(self):
        """同じ名前で 2 回呼ぶと HTTP も 2 回呼ぶ（キャッシュしない）。

        結果を再利用したい呼び出し側で ``functools.lru_cache`` 相当を被せる。
        公開側はキャッシュを持たない。
        """
        body = {"fields": []}
        with _salesforce([_response(json_body=body), _response(json_body=body)]) as (
            client,
            session,
            _,
        ):
            client.describe_object("Account")
            client.describe_object("Account")

        assert session.request.call_count == 2


class TestReportAccessDenied:
    """Reports API が 401 / 403 を返したときに限り、``SalesforceRequestError`` ではなく
    ``SalesforceError`` に変換されることを検証する。

    文字列一致ではなく HTTP ステータスコードだけで判定する設計なので、
    500 / 400 など他のステータスは **変換されず** 元のまま送出される
    （意図せず全エラーを飲み込んでしまう変更を見逃さないため）。
    """

    REPORT_ID = "00O000000000001"

    def test_get_converts_403_to_access_denied_error(self):
        """GET の 403 は Reports API 固有の権限エラーに変換する。

        元の SalesforceRequestError の ``detail`` は新しい例外に引き継がれ、
        メッセージには ``report_id`` が含まれるので画面から追いかけられる。
        """
        with (
            _salesforce([_response(403, text="Analytics API 権限がありません")]) as (
                client,
                _,
                _,
            ),
            pytest.raises(SalesforceError, match=r"(?s)HTTP 403.*00O000000000001"),
        ):
            client.report.get(self.REPORT_ID)

    def test_get_converts_401_to_access_denied_error(self):
        """401 でも再認証後の 2 回目 401 がレポート系に変換される。

        ``_client.request`` は 401 を 1 回だけ再認証してやり直すので、
        ここでも 2 回連続で 401 を返すよう並べて、**再認証を挟んだ後の**
        401 が対象例外へ変換されることを確認する。
        """
        unauthorized = _response(401, text="INVALID_SESSION_ID")
        unauthorized_after_reauth = _response(401, text="INVALID_SESSION_ID")
        with (
            _salesforce([unauthorized, unauthorized_after_reauth]) as (client, _, _),
            pytest.raises(SalesforceError, match=r"(?s)HTTP 401.*00O000000000001"),
        ):
            client.report.get(self.REPORT_ID)

    def test_get_does_not_convert_500(self):
        """500 は権限の問題ではないのでレポート系に変換しない。

        ``SalesforceRequestError`` のまま送出され、メッセージには HTTP コードと
        元の detail が残るので、切り分けの起点が壊れない。
        5xx はリトライされるので 3 回分の 500 を用意する。
        """
        responses = [_response(500, text="Server Error") for _ in range(3)]
        with (
            _salesforce(responses) as (client, _, _),
            patch("comken.toolbox.salesforce.client.time.sleep"),
            pytest.raises(SalesforceRequestError, match=r"(?s)HTTP 500.*Server Error"),
        ):
            client.report.get(self.REPORT_ID)

    def test_get_does_not_convert_400(self):
        """400 は権限の問題ではないのでレポート系に変換しない。"""
        with (
            _salesforce([_response(400, text="INVALID_FIELD")]) as (client, _, _),
            pytest.raises(SalesforceRequestError, match="INVALID_FIELD"),
        ):
            client.report.get(self.REPORT_ID)

    def test_describe_converts_403_to_access_denied_error(self):
        """describe() も 403 で ``SalesforceError`` に変換する。

        ``describe()`` は今までは一律 ``SalesforceRequestError`` を流していたので、
        レポート API 全体に対する権限エラーが分かりにくかった。401 / 403 は
        describe でも同じ「Reports API へのアクセス拒否」として扱う。
        """
        with (
            _salesforce([_response(403, text="Analytics API 権限がありません")]) as (
                client,
                _,
                _,
            ),
            pytest.raises(SalesforceError, match=r"(?s)HTTP 403.*00O000000000001"),
        ):
            client.report.describe(self.REPORT_ID)

    def test_run_async_post_converts_403_to_access_denied_error(self):
        """run_async() の POST（実行開始）でも 403 は ``SalesforceError``
        に変換される。インスタンスを開始する前の失敗なので、ポーリングには進まない。
        """
        with (
            _salesforce([_response(403, text="Analytics API 権限がありません")]) as (
                client,
                _,
                _,
            ),
            pytest.raises(SalesforceError, match=r"(?s)HTTP 403.*00O000000000001"),
        ):
            client.report.run_async(self.REPORT_ID)

    def test_get_403_raises_specific_access_denied_subclass(self):
        """``SalesforceReportAccessDeniedError`` は ``SalesforceError`` の
        子クラス。利用側は ``except SalesforceError`` も維持しつつ、
        専用の型でも捕捉できる（``report_id``/``status_code``/``detail`` 属性で
        機械的に判定できる）。
        """
        with (
            _salesforce([_response(403, text="Analytics API 権限がありません")]) as (
                client,
                _,
                _,
            ),
            pytest.raises(SalesforceReportAccessDeniedError) as caught,
        ):
            client.report.get(self.REPORT_ID)
        assert isinstance(caught.value, SalesforceError)
        assert caught.value.report_id == self.REPORT_ID
        assert caught.value.status_code == 403
        assert caught.value.detail == "Analytics API 権限がありません"


class TestSites:
    def test_solution_sandbox_is_a_salesforce_client(self):
        """組織クラスは共通の query / report / metrics をそのまま使える。"""
        assert issubclass(SolutionSandbox, SalesforceBase)
        auth = MagicMock()
        auth.request_token.return_value = ("TOKEN", INSTANCE_URL)
        with patch("comken.toolbox.salesforce.client.requests.Session"):
            sandbox = SolutionSandbox(auth=auth)
        assert callable(sandbox.query)
        assert sandbox.report is not None
        assert sandbox.metrics is not None

    def test_org_name_defaults_to_class_name(self):
        """計測の組織名は、指定しなければクラス名になる。"""
        session = MagicMock()
        session.headers = {}
        with (
            patch("comken.toolbox.salesforce.client.requests.Session", return_value=session),
            patch(
                "comken.toolbox.salesforce.auth.oauth_refresh.requests.post",
                return_value=_token_response(),
            ),
        ):
            site = SolutionSandbox(auth=RefreshTokenOAuth("CID", "RT", DOMAIN_URL))
        assert site.metrics.org_name == "SolutionSandbox"


class TestSiteFor:
    """レポートの URL から、つなぐ組織を決める（管理表に複数組織が混ざるため）。"""

    def test_url_of_a_registered_org(self):
        url = f"{SolutionSandbox.DOMAIN_URL}/lightning/r/Report/00O5g00000ABCDE/view"
        assert site_for(url) is SolutionSandbox

    def test_host_case_is_ignored(self):
        assert site_for(SolutionSandbox.DOMAIN_URL.upper()) is SolutionSandbox

    def test_surrounding_spaces_are_ignored(self):
        """表からコピーした値に空白が混ざっていても引ける。"""
        assert site_for(f"  {SolutionSandbox.DOMAIN_URL}/lightning  ") is SolutionSandbox

    def test_unknown_domain_raises(self):
        """未登録のドメインでは、黙って別組織へつながず止まる。"""
        with pytest.raises(SalesforceError) as error:
            site_for("https://other.my.salesforce.com/lightning/r/Report/00O5g00000ABCDE/view")
        assert SolutionSandbox.DOMAIN_URL in str(error.value)  # 登録済みの組織を案内する

    def test_report_id_alone_raises(self):
        """ID だけでは、どの組織のレポートか決められない。"""
        with pytest.raises(SalesforceError):
            site_for("00O5g00000ABCDE")

    def test_empty_raises(self):
        with pytest.raises(SalesforceError):
            site_for("")

    def test_registered_sites_are_salesforce_clients(self):
        """SITES に登録されているものは、すべて SalesforceBase の組織クラス。"""
        assert SITES
        assert all(issubclass(site, SalesforceBase) for site in SITES)

    def test_sites_order_is_deterministic_with_solution_first(self):
        """``SITES`` はモジュール名昇順なので ``Solution → SolutionSandbox`` の順で並ぶ。
        CLI が番号を見せるので、順序が崩れたら報告する。
        """
        assert (Solution, SolutionSandbox) == SITES


class TestDisplayName:
    """``SalesforceBase.display_name()`` は人が読む組織名を返す。"""

    def test_returns_class_name_when_display_name_is_empty(self):
        """``DISPLAY_NAME`` を設定していないクラスではクラス名を返す。"""

        class _AnonymousSite(SalesforceBase):
            OWNER = "test_salesforce / テスト"

        assert _AnonymousSite.display_name() == "_AnonymousSite"

    def test_returns_display_name_when_set(self):
        """``DISPLAY_NAME`` を設定したクラスではその値をそのまま返す。"""

        class _LabeledSite(SalesforceBase):
            DISPLAY_NAME = "テスト組織"
            OWNER = "test_salesforce / テスト"

        assert _LabeledSite.display_name() == "テスト組織"

    def test_solution_uses_its_display_name(self):
        """``Solution`` は組織クラスに書いた表示名を返す。"""
        assert Solution.display_name() == "Solution 組織"

    def test_solution_sandbox_uses_sandbox_display_name(self):
        """サンドボックスの表示名は、本番の表示名に「（サンドボックス）」を付けたもの。"""
        assert SolutionSandbox.display_name() == "Solution 組織（サンドボックス）"


class TestCallbackUrl:
    """``SalesforceBase.CALLBACK_URL`` は Refresh Token Flow の受け口既定値を持つ。"""

    def test_default_callback_url_is_localhost(self):
        """既定では ``https://localhost:8080/auth/callback`` を返す（上書きしなければ）。"""
        assert SalesforceBase.CALLBACK_URL == "https://localhost:8080/auth/callback"

    def test_registered_sites_inherit_default_callback_url(self):
        """``SITES`` の組織クラスは既定の Callback URL をそのまま使う。"""
        for site in SITES:
            assert site.CALLBACK_URL == "https://localhost:8080/auth/callback"


class TestSiteSelectionError:
    """対話的な組織選択で、番号にも組織名にも一致しなかったときのメッセージ。"""

    def test_message_includes_the_user_answer(self):
        """入力値がそのままメッセージへ出て、ユーザーが何を間違えたか分かる。"""
        error = _site_selection_error("99", ["Solution", "SolutionSandbox"])
        assert isinstance(error, SalesforceError)
        assert "99" in str(error)

    def test_message_lists_the_registered_sites(self):
        """登録済みの組織名を列挙し、打ち間違いを直せるようにする。"""
        message = str(_site_selection_error("99", ["Solution", "SolutionSandbox"]))
        assert "Solution" in message
        assert "SolutionSandbox" in message

    def test_empty_list_does_not_crash(self):
        """登録済み組織が0件のときでも、メッセージ生成で落ちない。"""
        error = _site_selection_error("?", [])
        assert "?" in str(error)


class TestCredentialsInitialization:
    """DPAPI に入れた資格情報から組み立てる経路（既定は Refresh Token Flow）。"""

    def _store(self, tmp_path):
        path = tmp_path / "system-id.enc"
        save_credentials(
            {
                "solution_sandbox": {
                    "api_client_id": "CID",
                    "api_client_secret": "CSECRET",
                    "api_refresh_token": "RTOKEN",
                }
            },
            path,
        )
        return path

    def test_uses_the_class_credential_prefix(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store, "CREDENTIALS_PATH", self._store(tmp_path))
        session = MagicMock()
        session.headers = {}
        with (
            patch("comken.toolbox.salesforce.client.requests.Session", return_value=session),
            patch(
                "comken.toolbox.salesforce.auth.oauth_refresh.requests.post",
                return_value=_token_response(),
            ) as post,
        ):
            sf = Solution(sandbox=True)

        assert isinstance(sf, SolutionSandbox), "sandbox=True ならサンドボックスのクラスで作られる"
        assert post.call_args.args[0] == f"{SolutionSandbox.DOMAIN_URL}/services/oauth2/token"
        assert post.call_args.kwargs["data"]["client_id"] == "CID"
        assert post.call_args.kwargs["data"]["client_secret"] == "CSECRET"

    def test_prefix_argument_switches_the_account(self, tmp_path, monkeypatch):
        """本番とテストの切り替えは、システム名を差し替えるだけで済む。"""
        path = self._store(tmp_path)
        save_credentials(
            {
                "sandbox_test": {
                    "api_client_id": "TEST-CID",
                    "api_client_secret": "TEST-SECRET",
                    "api_refresh_token": "TEST-RTOKEN",
                }
            },
            path,
        )
        monkeypatch.setattr(store, "CREDENTIALS_PATH", path)
        session = MagicMock()
        session.headers = {}
        with (
            patch("comken.toolbox.salesforce.client.requests.Session", return_value=session),
            patch(
                "comken.toolbox.salesforce.auth.oauth_refresh.requests.post",
                return_value=_token_response(),
            ) as post,
        ):
            SolutionSandbox(prefix="sandbox_test")

        assert post.call_args.kwargs["data"]["client_id"] == "TEST-CID"

    def test_unset_prefix_raises(self, tmp_path, monkeypatch):
        """CREDENTIAL_PREFIX を決めていない基底クラスからは作れない。"""

        class PrefixUnsetSalesforce(SalesforceBase):
            DOMAIN_URL = DOMAIN_URL
            OWNER = "test_salesforce / テスト"

        monkeypatch.setattr(store, "CREDENTIALS_PATH", self._store(tmp_path))
        with pytest.raises(CredentialError):
            PrefixUnsetSalesforce()

    def test_missing_credential_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store, "CREDENTIALS_PATH", tmp_path / "system-id.enc")
        with pytest.raises(CredentialNotFoundError):
            SolutionSandbox()


class TestApiMetrics:
    def test_writes_header_once_then_appends(self, tmp_path):
        """CSV は初回だけ見出しを書き、2回目以降は追記する。"""
        path = tmp_path / "metrics.csv"
        for _ in range(2):
            metrics = APIMetrics("site_a")
            metrics.record_call("report", 0.5)
            metrics.append_csv(path)

        lines = [line for line in path.read_text(encoding="utf-8-sig").splitlines() if line]
        assert lines[0].startswith("日時,組織")
        assert len(lines) == 3, "見出し1行 + データ2行"

    def test_records_error_and_retry_counts(self):
        metrics = APIMetrics("site_a")
        metrics.record_call("crud", 0.1, is_error=True)
        metrics.record_retry("crud", "再認証")

        stat = metrics.component_stats()["crud"]
        assert (stat.calls, stat.errors, stat.retries) == (1, 1, 1)
        assert metrics.retry_reason_counts() == {"再認証": 1}

    def test_truncated_report_is_not_duplicated(self):
        metrics = APIMetrics("site_a")
        metrics.record_truncated_report("00O1")
        metrics.record_truncated_report("00O1")
        assert metrics.truncated_reports == ["00O1"]

    @pytest.mark.parametrize("limit_info", ["", "api-usage=broken", "other=1/2", "api-usage=1"])
    def test_unparsable_limit_info_is_ignored(self, limit_info):
        """解釈できないヘッダーで本処理を止めない。"""
        metrics = APIMetrics("site_a")
        metrics.update_api_usage(limit_info)
        assert metrics.api_usage is None

    def test_log_summary_reports_usage_percentage(self, caplog):
        metrics = APIMetrics("site_a")
        metrics.record_call("query", 1.0)
        metrics.update_api_usage("api-usage=1500/15000")
        with caplog.at_level("INFO"):
            metrics.log_summary()
        assert "10.0%" in caplog.text


class TestSalesforceBulkQuery:
    """``SalesforceBase.bulk_query()`` を Bulk API 2.0 Query のフローで検証する。

    ジョブ作成 → 状態ポーリング → 結果ページ送りを実通信なしでテストする。
    通信は既存の ``_salesforce()`` ヘルパーと同じくモックする。
    """

    # ジョブ作成 / ポーリング / 結果ページで共通するパス
    JOB_ID = "7500g000000001AAA"
    JOB_PATH = f"/services/data/v67.0/jobs/query/{JOB_ID}"
    RESULTS_PATH = f"/services/data/v67.0/jobs/query/{JOB_ID}/results"
    SOQL = "SELECT Id, Name FROM Account"

    def _job_create(self, job_id: str | None = None) -> MagicMock:
        job_id = job_id or self.JOB_ID
        return _response(json_body={"id": job_id, "operation": "query"})

    def _job_state(self, state: str, **extra: object) -> MagicMock:
        return _response(json_body={"id": self.JOB_ID, "state": state, **extra})

    def _results_page(self, csv_text: str, locator: str | None = None) -> MagicMock:
        headers = {"Content-Type": "text/csv"}
        if locator is not None:
            headers["Sforce-Locator"] = locator
        return _response(text=csv_text, headers=headers)

    def test_returns_full_result_with_pagination(self):
        """ジョブ作成 → InProgress 2回 → JobComplete → 結果2ページで全行取得。"""
        # 結果の CSV はカンマ・改行・" を含む値、0012、空欄、日本語を含む
        # 1件目: BillingCity が空欄（null）+ 改行入り + 日本語 を含むセル
        # 2件目: Name に "" のエスケープ、3件目はカンマ入り
        page1_csv = (
            "Id,Name,BillingCity\n"
            '0012,"Acme, Inc.",\n'  # 1件目: BillingCity が空文字（null）
            '0013,"Say ""hi""",東京\n'  # 2件目: "" のエスケープ + 日本語
        )
        page2_csv = 'Id,Name,BillingCity\n0014,"Beta, Co.",Osaka\n'
        responses = [
            self._job_create(),
            self._job_state("InProgress"),
            self._job_state("InProgress"),
            self._job_state("JobComplete"),
            self._results_page(page1_csv, locator="NEXT_LOCATOR"),
            self._results_page(page2_csv, locator="null"),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            patch("comken.toolbox.salesforce.client.time.sleep"),
        ):
            table = client.bulk_query(self.SOQL)

        assert table.columns == ["Id", "Name", "BillingCity"]
        rows = table.to_rows()
        # 全行（ページまたぎで2+1=3件）
        assert [row["Id"] for row in rows] == ["0012", "0013", "0014"]
        # 文字列のまま（"0012" が "12" に化けない）
        assert rows[0]["Id"] == "0012"
        # 空欄（null）は空文字
        assert rows[0]["BillingCity"] == ""
        # カンマ入り値
        assert rows[0]["Name"] == "Acme, Inc."
        # " のエスケープ解除
        assert rows[1]["Name"] == 'Say "hi"'
        # 日本語
        assert rows[1]["BillingCity"] == "東京"
        # 2ページ目
        assert rows[2]["Name"] == "Beta, Co."
        # 結果ページには Accept: text/csv が渡る
        results_call_args = [
            call
            for call in session.request.call_args_list
            if call[0][1].endswith(self.RESULTS_PATH)
            or call[0][1].startswith(INSTANCE_URL + self.RESULTS_PATH + "?locator=")
        ]
        assert len(results_call_args) == 2
        assert results_call_args[0][1].get("headers", {}).get("Accept") == "text/csv"
        # 2ページ目は URL に ?locator=... が含まれる
        assert "locator=NEXT_LOCATOR" in results_call_args[1][0][1]
        # 計測の component は "bulk"
        assert client.metrics.component_stats()["bulk"].calls == 6

    def test_utf8_decoding_when_charset_missing(self):
        """Content-Type に charset が無くても日本語が化けない（ISO-8859-1 復号を回避）。"""
        csv_text = "Id,Name\n0012,山田\n0013,鈴木\n"
        csv_bytes = csv_text.encode("utf-8")
        # Content-Type に charset を付けない（requests は本来 ISO-8859-1 で復号する）
        # 結果ページだけ手で作る。``_response()`` ヘルパは ``.text`` にもそのまま
        # 入るので、本物の requests の挙動（charset なしは ISO-8859-1 復号）を再現
        # できない。``_body_of`` の charset なしの分岐が ``response.text`` を
        # そのまま返してしまうと、このテストが落ちるように作る。
        results_response = MagicMock()
        results_response.status_code = 200
        results_response.content = csv_bytes
        # charset 無しだと requests は ISO-8859-1 で復号するため、``.text``
        # は壊れた値になる
        results_response.text = csv_bytes.decode("iso-8859-1")
        results_response.headers = {"Content-Type": "text/csv", "Sforce-Locator": "null"}
        results_response.json.return_value = {}
        responses = [
            self._job_create(),
            self._job_state("JobComplete"),
            results_response,
        ]
        with _salesforce(responses) as (client, _, _):
            table = client.bulk_query(self.SOQL)

        assert table.to_rows()[0]["Name"] == "山田"
        assert table.to_rows()[1]["Name"] == "鈴木"

    def test_zero_rows_returns_table_with_columns(self):
        """0 件（見出しだけ）でも列あり・0行の Table を返す。"""
        csv_text = "Id,Name,BillingCity\n"
        responses = [
            self._job_create(),
            self._job_state("JobComplete"),
            self._results_page(csv_text, locator="null"),
        ]
        with _salesforce(responses) as (client, _, _):
            table = client.bulk_query(self.SOQL)

        assert table.columns == ["Id", "Name", "BillingCity"]
        assert table.to_rows() == []

    def test_failed_state_raises_with_error_message(self):
        """Failed で例外（errorMessage が文言に入る）。"""
        responses = [
            self._job_create(),
            self._job_state("Failed", errorMessage="INVALID_FIELD: Bogus__c"),
        ]
        with (
            _salesforce(responses) as (client, _, _),
            pytest.raises(SalesforceError) as caught,
        ):
            client.bulk_query(self.SOQL)
        message = str(caught.value)
        assert "Failed" in message
        assert "INVALID_FIELD: Bogus__c" in message
        assert "対処" in message

    def test_timeout_aborts_job_then_raises(self):
        """``BULK_TIMEOUT_SECONDS`` を超えると Aborted の PATCH が送られ、例外が出る。

        タイムアウト発火を確実にするため ``BULK_TIMEOUT_SECONDS`` を小さくし、
        ``time.monotonic`` をモックして1回目で deadline を超えるようにする。
        """
        # クライアント側の小さいタイムアウトで試す
        small_timeout = 1
        responses = [
            self._job_create(),
            # 1回目: InProgress → そのまま
            self._job_state("InProgress"),
            # 2回目: InProgress → deadline 超過でタイムアウト
            self._job_state("InProgress"),
            # Aborted の PATCH レスポンス
            _response(json_body={"id": self.JOB_ID, "state": "Aborted"}),
        ]
        # monotonic の戻り値: 初回=0, 1回目=0(未超過), 2回目=100(超過)
        monotonic_values = iter([0.0, 0.0, 100.0])
        with (
            _salesforce(responses) as (client, session, _),
            patch(
                "comken.toolbox.salesforce.client.time.monotonic",
                side_effect=lambda: next(monotonic_values),
            ),
            patch("comken.toolbox.salesforce.client.time.sleep"),
            patch.object(SalesforceBase, "BULK_TIMEOUT_SECONDS", small_timeout),
            pytest.raises(SalesforceError, match=r"以内に終わりません"),
        ):
            client.bulk_query(self.SOQL)
        # Aborted の PATCH が送られている
        patch_calls = [call for call in session.request.call_args_list if call[0][0] == "PATCH"]
        assert len(patch_calls) == 1
        assert patch_calls[0][1]["json"] == {"state": "Aborted"}

    def test_aborted_state_raises_with_error_message(self):
        """Aborted 状態も Failed と同様に例外（errorMessage が文言に入る）。"""
        responses = [
            self._job_create(),
            self._job_state("Aborted", errorMessage="Aborted by user"),
        ]
        with (
            _salesforce(responses) as (client, _, _),
            pytest.raises(SalesforceError, match=r"(?s)Aborted.*Aborted by user"),
        ):
            client.bulk_query(self.SOQL)

    def test_page_header_mismatch_raises(self):
        """2ページ目の見出しが違うと例外。"""
        page1 = "Id,Name\n0012,Acme\n"
        page2 = "Id,BillingCity\n0013,Beta\n"
        responses = [
            self._job_create(),
            self._job_state("JobComplete"),
            self._results_page(page1, locator="NEXT"),
            self._results_page(page2, locator="null"),
        ]
        with (
            _salesforce(responses) as (client, _, _),
            pytest.raises(SalesforceError, match=r"(?s)見出しが一致しません"),
        ):
            client.bulk_query(self.SOQL)

    def test_data_row_with_short_width_raises(self):
        """データ行が見出しより短いと ``SalesforceError`` で停止する。

        短い行を空文字で黙って埋める実装だと、列がずれたまま返って気づけない
        ため、行番号・見出し列数・データ列数・対処文を添えて例外にする。
        """
        page1 = "Id,Name,BillingCity\n0012,Acme,\n0013\n"  # 2 行目が 1 列しかない
        responses = [
            self._job_create(),
            self._job_state("JobComplete"),
            self._results_page(page1, locator="null"),
        ]
        with (
            _salesforce(responses) as (client, _, _),
            pytest.raises(SalesforceError, match=r"(?s)3行目.*列数が一致しません.*3列.*1列.*対処"),
        ):
            client.bulk_query(self.SOQL)

    def test_data_row_with_long_width_raises(self):
        """データ行が見出しより長いと ``SalesforceError`` で停止する。

        長い行の余りを黙って捨てると、列がずれたまま返って気づけないため、
        短い行と同様に例外にする。
        """
        page1 = "Id,Name\n0012,Acme,Tokyo,Extra\n"  # 2 行目が 4 列ある
        responses = [
            self._job_create(),
            self._job_state("JobComplete"),
            self._results_page(page1, locator="null"),
        ]
        with (
            _salesforce(responses) as (client, _, _),
            pytest.raises(SalesforceError, match=r"(?s)2行目.*列数が一致しません.*2列.*4列"),
        ):
            client.bulk_query(self.SOQL)

    def test_dry_run_still_calls_bulk_query(self):
        """dry-run でも読み取りは通常どおり実行する（bulk_query は副作用なし）。"""
        csv_text = "Id,Name\n0012,Acme\n"
        responses = [
            self._job_create(),
            self._job_state("JobComplete"),
            self._results_page(csv_text, locator="null"),
        ]
        with (
            _salesforce(responses) as (client, session, _),
            dry_run(),
        ):
            table = client.bulk_query(self.SOQL)
        assert table.to_rows()[0]["Name"] == "Acme"
        session.request.assert_called()


class TestSalesforceBodyOfCharset:
    """``_body_of()`` は Content-Type の charset を見て本文の復号を切り替える。

    charset がない場合は ``response.content`` を UTF-8 で復号して ISO-8859-1
    復号を回避し、charset がある場合は ``response.text``（requests が charset
    で復号した結果）を使う。
    """

    def test_uses_text_when_charset_is_present(self):
        """Content-Type に ``charset=UTF-8`` が付いていれば ``response.text`` を使う。

        ``response.text`` が ``response.content`` の UTF-8 復号結果になっている
        ことを確かめる。日本語を含む CSV を charset 付きで返すレスポンスでも
        問題なく読める。
        """
        csv_bytes = "Id,Name\n0012,山田\n".encode()
        response = MagicMock()
        response.status_code = 200
        response.content = csv_bytes
        # ``response.text`` は requests が charset で復号した結果を返す
        response.text = csv_bytes.decode("utf-8")
        response.headers = {"Content-Type": "text/csv; charset=UTF-8"}
        response.json.return_value = {}

        body = SalesforceBase._body_of(response)
        assert body == "Id,Name\n0012,山田\n"

    def test_decodes_content_as_utf8_when_charset_missing(self):
        """Content-Type に charset が無いときは ``response.content`` を UTF-8 で復号する。

        ``response.text`` を ISO-8859-1 で復号した壊れた値にしても、UTF-8 で
        正しく読める。
        """
        csv_bytes = "Id,Name\n0012,山田\n".encode()
        response = MagicMock()
        response.status_code = 200
        response.content = csv_bytes
        # charset 無しだと requests は ISO-8859-1 で復号するため、``response.text``
        # は壊れた値になる
        response.text = csv_bytes.decode("iso-8859-1")
        response.headers = {"Content-Type": "text/csv"}
        response.json.return_value = {}

        body = SalesforceBase._body_of(response)
        assert body == "Id,Name\n0012,山田\n"

    def test_returns_none_when_content_is_empty(self):
        """本文が空（``response.content`` が falsy）のときは ``None`` を返す。"""
        response = MagicMock()
        response.status_code = 204
        response.content = b""
        response.headers = {"Content-Type": "text/csv"}

        assert SalesforceBase._body_of(response) is None


class TestBulkQueryEmptyPage:
    """0 件で本文が空のときは、空ページを「0 行」として扱う。

    Salesforce は 0 件のときに結果 CSV の本文を空で返す場合があり、そのとき
    1 ページ目が空なら「列も空・0 行の ``Table``」を返す。後続ページで空が
    返るのは通信エラーなので、引き続き ``SalesforceError`` で止める。
    """

    def _csv_response(self, locator: str = "null") -> MagicMock:
        """本文が空の結果ページを返すモック。

        ``_body_of()`` は空本文を ``None`` に丸めるので、空ページを表すために
        ``content`` も空バイト列にする。
        """
        response = MagicMock()
        response.status_code = 200
        response.content = b""
        response.text = ""
        response.headers = {"Content-Type": "text/csv", "Sforce-Locator": locator}
        response.json.return_value = {}
        return response

    def test_empty_first_page_returns_empty_table(self):
        """1 ページ目が空本文のときは列が空・0 行の ``Table`` を返す。"""
        responses = [
            _response(json_body={"id": "7500g000000001AAA", "operation": "query"}),
            _response(json_body={"id": "7500g000000001AAA", "state": "JobComplete"}),
            self._csv_response(locator="null"),
        ]
        with _salesforce(responses) as (client, _, _):
            table = client.bulk_query("SELECT Id, Name FROM Account")

        assert table.columns == []
        assert table.to_rows() == []
