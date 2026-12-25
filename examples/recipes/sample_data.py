"""レシピで使う見本の表と、外部のシステムの代わり。

``Fake`` で始まるクラスは、組織・Office・ネットワークが無くても動かすための代わり。
メソッドの名前と引数は本物と同じ（ずれたら tests/test_recipes.py が落ちる）。
"""

from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Self

from comken.core.table import Table
from comken.exceptions import SalesforceInsertError
from comken.toolbox.csv import CSV
from comken.toolbox.outlook import MailMessage
from comken.toolbox.teams import CardColor


def sales() -> Table:
    """売上の明細。顧客 1009 はマスタに無い。"""
    columns = ["注文番号", "日付", "支店", "顧客ID", "商品", "数量", "金額"]
    rows = [
        ("A001", "2026/12/01", "東京", "1001", "りんご", 2, 300),
        ("A002", "2026/12/01", "大阪", "1002", "みかん", 5, 500),
        ("A003", "2026/12/02", "東京", "1001", "みかん", 1, 100),
        ("A004", "2026/12/03", "東京", "1003", "りんご", 4, 600),
        ("A005", "2026/12/05", "大阪", "1009", "ぶどう", 1, 900),
    ]
    return Table(columns, [dict(zip(columns, row, strict=True)) for row in rows])


def customers() -> Table:
    """顧客マスタ。Excel から読んだときのように、ID は数値。1004 は売上が無い。"""
    columns = ["ID", "顧客名", "地区"]
    rows = [
        (1001, "青木商店", "東"),
        (1002, "井上商事", "西"),
        (1003, "上田物産", "東"),
        (1004, "江口堂", "西"),
    ]
    return Table(columns, [dict(zip(columns, row, strict=True)) for row in rows])


def mail(subject: str, body: str = "") -> MailMessage:
    """受信メール 1 通。"""
    received_at = datetime(2026, 12, 25, 9, 0, tzinfo=timezone(timedelta(hours=9)))
    return MailMessage(subject, "青木", "aoki@example.co.jp", received_at, body, False)


class _Fake:
    """``with`` で使えて、頼まれたことを ``sent`` に残す。"""

    def __init__(self) -> None:
        self.sent: list[Any] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        pass


class FakeSalesforce(_Fake):
    """``SalesforceBase`` の代わり。``Name`` が空のレコードは作れない。"""

    def __init__(self, table: Table | None = None) -> None:
        super().__init__()
        self.table = table or Table(["Id"], [])

    def query(self, soql: str) -> Table:
        return self.table

    def insert_many(self, object_name: str, records: list[dict[str, Any]] | Table) -> list[str]:
        record_ids, failures = [], []
        for index, record in enumerate(records):
            if record.get("Name") == "":
                record_ids.append("")
                failures.append((index, "Name は必須です"))
            else:
                record_ids.append(f"a0{index + 1:016d}")
                self.sent.append((object_name, dict(record)))
        if failures:
            raise SalesforceInsertError(object_name, record_ids, failures)
        return record_ids

    def update(self, object_name: str, record_id: str, data: dict[str, Any]) -> None:
        self.sent.append((object_name, record_id, data))


class FakeAccess(_Fake):
    """``AccessDatabase`` の代わり。テーブル・クエリの名前で表を返す。"""

    def __init__(self, tables: dict[str, Table]) -> None:
        super().__init__()
        self.tables = tables

    def read_table(self, source: str) -> Table:
        return self.tables[source]

    def set_temp_vars(self, values: Mapping[str, Any]) -> None:
        self.sent.append(dict(values))

    def run_query(self, name: str) -> None:
        self.sent.append(name)

    def export_csv(self, source: str, dst: str | Path, encoding: str = "cp932") -> None:
        with CSV(dst, encoding=encoding) as csv:
            csv.replace(self.tables[source])


class FakeOutlook(_Fake):
    """``Outlook`` の代わり。"""

    def __init__(self, messages: Sequence[MailMessage] = ()) -> None:
        super().__init__()
        self.messages = messages

    def read_messages(
        self, subject_contains: str = "", days: int = 7, folder: str = ""
    ) -> Iterator[MailMessage]:
        return (message for message in self.messages if subject_contains in message.subject)

    def save_draft(
        self,
        to: str | Sequence[str],
        subject: str,
        body: str,
        attachments: Sequence[str | Path] | None = None,
        cc: str | Sequence[str] = "",
    ) -> None:
        self.sent.append((to, subject, [Path(path).name for path in attachments or ()]))


class FakeTeams(_Fake):
    """``TeamsNotifier`` の代わり。"""

    def send(self, title: str, body: str = "", color: str = CardColor.DEFAULT) -> None:
        self.sent.append((title, body))


class FakeBox(_Fake):
    """``Box`` の代わり。"""

    def upload(self, path: Path, destination: Sequence[str]) -> None:
        self.sent.append("/".join([*destination, path.name]))


class FakeExcelCOM(_Fake):
    """``ExcelCOMHandler`` の代わり。"""

    def refresh_all(self) -> None:
        self.sent.append("更新")

    def save(self) -> None:
        self.sent.append("保存")

    def save_as(
        self,
        path: str | Path,
        read_pw: str = "",
        write_pw: str = "",
        file_format: int | None = None,
    ) -> None:
        self.sent.append((Path(path).name, bool(read_pw)))
        Path(path).write_bytes(b"")


def fake_read_report(key: str, *, schedule_key: str | None = None) -> Table:
    """``read_report()`` の代わり。どの管理番号でも売上の明細を返す。"""
    return sales()
