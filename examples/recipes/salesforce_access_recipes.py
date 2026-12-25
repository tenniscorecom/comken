"""Salesforce・Access とほかの表をつなぐ。

``FakeSalesforce`` と ``FakeAccess`` は見本用の代わり。実際には次のように書く::

    with Solution() as sf: ...
    with AccessDatabase(config.ACCESS.DATABASE_PATH) as access: ...
"""

from pathlib import Path

from comken.core.table import Table
from comken.core.text import normalize
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel
from examples.recipes.sample_data import FakeAccess, FakeSalesforce, customers, sales

ACCOUNTS = Table(
    ["Id", "Code__c", "Name"],
    [
        {"Id": "001A", "Code__c": "1001", "Name": "青木商店"},
        {"Id": "001B", "Code__c": "1002", "Name": "井上"},
    ],
)


def salesforce_to_excel(folder: Path) -> list[str]:
    """SOQL の結果を、見出しを日本語にして Excel に書く。

    >>> salesforce_to_excel(folder)
    ['顧客コード', '顧客名']
    """
    sf = FakeSalesforce(ACCOUNTS)
    table = sf.query("SELECT Code__c, Name FROM Account").select(
        "顧客コード", "顧客名", aliases={"顧客コード": "Code__c", "顧客名": "Name"}
    )
    with Excel(folder / "顧客.xlsx") as excel:
        excel.write("PY_顧客", "PY_T_顧客", table)
    return table.columns


def access_to_csv(folder: Path) -> int:
    """Access のクエリの結果を、絞ってから CSV に書く。

    >>> access_to_csv(folder)
    2
    """
    access = FakeAccess({"Q_売上": sales()})
    table = access.read_table("Q_売上").filter(lambda row: row["支店"] == "大阪")
    with CSV(folder / "大阪.csv") as csv:
        csv.replace(table)
    return len(table)


def csv_to_salesforce(folder: Path) -> int:
    """CSV の行を、列名を API 名に変えてまとめて作る。

    >>> csv_to_salesforce(folder)
    4
    """
    with CSV(folder / "顧客.csv") as csv:
        csv.replace(customers())
    sf = FakeSalesforce()
    with CSV(folder / "顧客.csv", read_only=True) as csv:
        table = csv.read().select("Code__c", "Name", aliases={"Code__c": "ID", "Name": "顧客名"})
    return len(sf.insert_many("Account", table))


def insert_only_missing() -> list[str]:
    """Salesforce にまだ無い顧客だけを作る。

    >>> insert_only_missing()
    ['上田物産', '江口堂']
    """
    sf = FakeSalesforce(ACCOUNTS)
    accounts = sf.query("SELECT Id, Code__c, Name FROM Account")
    missing = customers().match(accounts, key="ID", other_key="Code__c").only_self
    records = missing.select("Code__c", "Name", aliases={"Code__c": "ID", "Name": "顧客名"})
    sf.insert_many("Account", records)
    return records.column("Name")


def update_only_changed() -> list[tuple]:
    """名前が違うレコードだけを更新する。

    >>> update_only_changed()
    [('Account', '001B', {'Name': '井上商事'})]
    """
    sf = FakeSalesforce(ACCOUNTS)
    accounts = sf.query("SELECT Id, Code__c, Name FROM Account")
    for row in customers().match(accounts, key="ID", other_key="Code__c").matched:
        if row["顧客名"] != row["Name"]:
            sf.update("Account", row["Id"], {"Name": row["顧客名"]})
    return sf.sent


def save_created_ids() -> Table:
    """作ったレコードの Id を、元の表の横に付ける。

    >>> save_created_ids()[0]
    {'ID': 1001, '顧客名': '青木商店', '地区': '東', 'SalesforceID': 'a00000000000000001'}
    """
    sf = FakeSalesforce()
    table = customers()
    record_ids = sf.insert_many("Customer__c", [{"Name": row["顧客名"]} for row in table])
    rows = [
        {**row, "SalesforceID": record_id} for row, record_id in zip(table, record_ids, strict=True)
    ]
    return Table([*table.columns, "SalesforceID"], rows)


def link_parent_record() -> list[dict]:
    """明細に親の Id を付けてから作る。親が無い行は作らない。

    >>> link_parent_record()[0]
    {'Name': 'A001', 'Account__c': '001A'}
    """
    sf = FakeSalesforce(ACCOUNTS)
    parent_ids = sf.query("SELECT Id, Code__c FROM Account").lookup("Code__c", "Id")
    records = [
        {"Name": row["注文番号"], "Account__c": parent_ids[normalize(row["顧客ID"])]}
        for row in sales()
        if normalize(row["顧客ID"]) in parent_ids
    ]
    sf.insert_many("Order__c", records)
    return records


def query_by_ids_in_table() -> str:
    """表にある番号だけを SOQL で取る。

    >>> query_by_ids_in_table()
    "SELECT Id, Name FROM Account WHERE Code__c IN ('1001', '1002', '1003', '1009')"
    """
    codes = ", ".join(f"'{code}'" for code in dict.fromkeys(sales().column("顧客ID")))
    return f"SELECT Id, Name FROM Account WHERE Code__c IN ({codes})"


def access_master_with_duplicates() -> dict:
    """同じ名前が何行もあるマスタを、最初の行で引く。

    >>> access_master_with_duplicates()
    {'青木': 'X1', '井上': 'X3'}
    """
    rows = [("青木", "X1"), ("青木 ", "X2"), ("井上", "X3")]
    master = Table(["会社", "番号"], [{"会社": name, "番号": number} for name, number in rows])
    table = FakeAccess({"TM_会社": master}).read_table("TM_会社")
    return table.drop_duplicates("会社").lookup("会社", "番号")


def compare_access_and_salesforce() -> dict[str, int]:
    """Access と Salesforce のどちらかにしか無い顧客を数える。

    >>> compare_access_and_salesforce()
    {'両方': 2, 'Access だけ': 2, 'Salesforce だけ': 0}
    """
    access = FakeAccess({"TM_顧客": customers()})
    accounts = FakeSalesforce(ACCOUNTS).query("SELECT Id, Code__c, Name FROM Account")
    result = access.read_table("TM_顧客").match(accounts, key="ID", other_key="Code__c")
    return {
        "両方": len(result.matched),
        "Access だけ": len(result.only_self),
        "Salesforce だけ": len(result.only_other),
    }
