"""いくつもの toolbox をつないだ、仕事 1 つ分の流れ。

``Fake`` で始まるものは見本用の代わり。実際には次のように書く::

    with AccessDatabase(config.ACCESS.DATABASE_PATH) as access: ...
    with Solution() as sf: ...
    with Outlook() as outlook: ...
    with MyBox() as box: box.login() ...
    with ExcelCOMHandler(path) as book: ...
    teams = TeamsNotifier(Credentials("teams_daily").webhook_url)
    read_report("1003")
"""

from datetime import date
from pathlib import Path

import comken
from comken.core.dates import month_end, month_start
from comken.core.files import find_dated_file, zip_files
from comken.core.state import State
from comken.core.table import Table
from comken.core.text import normalize
from comken.exceptions import ComkenError, SalesforceInsertError
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel
from comken.toolbox.teams import CardColor, TeamsNotifier
from examples.recipes.sample_data import (
    FakeAccess,
    FakeBox,
    FakeExcelCOM,
    FakeOutlook,
    FakeSalesforce,
    FakeTeams,
    customers,
    fake_read_report,
    mail,
    sales,
)

TODAY = date(2026, 12, 25)


# ━━ 集めて、帳票にして、届ける ━━


def access_to_excel_to_mail(folder: Path) -> list:
    """Access → Excel → Outlook: クエリの結果を帳票にして、下書きに添付する。

    >>> access_to_excel_to_mail(folder)
    [('aoki@example.co.jp', '売上 2026/12/25', ['売上_20261225.xlsx'])]
    """
    with FakeAccess({"Q_売上": sales()}) as access:
        table = access.read_table("Q_売上")
    path = folder / f"売上_{TODAY:%Y%m%d}.xlsx"
    with Excel(path) as excel:
        excel.write("PY_売上", "PY_T_売上", table)
    # Excel を閉じて保存が終わってから添付する
    with FakeOutlook() as outlook:
        outlook.save_draft(
            to="aoki@example.co.jp",
            subject=f"売上 {TODAY:%Y/%m/%d}",
            body=f"{len(table)} 件です。添付をご確認ください。",
            attachments=[path],
        )
        return outlook.sent


def monthly_access_to_box(folder: Path) -> list:
    """Access → CSV → zip → Box: 今月分を書き出し、まとめて Box に置く。

    >>> monthly_access_to_box(folder)
    ['売上/2026年/売上_202612.zip']
    """
    path = folder / f"売上_{TODAY:%Y%m}.csv"
    with FakeAccess({"Q_売上_期間": sales()}) as access:
        # クエリの条件に [TempVars]![開始日] のように書いておく
        access.set_temp_vars({"開始日": month_start(TODAY), "終了日": month_end(TODAY)})
        access.export_csv("Q_売上_期間", path)
    archive = zip_files([path], path.with_suffix(".zip"))
    with FakeBox() as box:
        box.upload(archive, ["売上", f"{TODAY:%Y}年"])
        return box.sent


def report_with_master_to_box(folder: Path) -> tuple[list, list]:
    """Salesforce レポート + Access → Excel → Box → Teams: 顧客名を付けて支店別に置く。

    >>> report_with_master_to_box(folder)
    (['支店別/支店別売上.xlsx'], [('支店別売上を置きました', '4 件（マスタに無い顧客 1 件）')])
    """
    report = fake_read_report("1003")
    with FakeAccess({"TM_顧客": customers()}) as access:
        master = access.read_table("TM_顧客")
    result = report.match(master, key="顧客ID", other_key="ID")
    path = folder / "支店別売上.xlsx"
    with Excel(path) as excel:
        for branch, group in result.matched.group_by("支店").items():
            excel.write(f"PY_{branch}", f"PY_T_{branch}", group)
        excel.write("PY_マスタに無い", "PY_T_マスタに無い", result.only_self)
    with FakeBox() as box:
        box.upload(path, ["支店別"])
    teams = FakeTeams()
    teams.send(
        "支店別売上を置きました",
        f"{len(result.matched)} 件（マスタに無い顧客 {len(result.only_self)} 件）",
    )
    return box.sent, teams.sent


def mail_to_each_branch(folder: Path) -> list:
    """CSV + Excel → Excel → Outlook: 支店ごとに帳票を分け、宛先の表を見て下書きを作る。

    >>> for draft in mail_to_each_branch(folder): print(draft)
    ('tokyo@example.co.jp', '東京 売上', ['売上_東京.xlsx'])
    ('osaka@example.co.jp', '大阪 売上', ['売上_大阪.xlsx'])
    """
    with CSV(folder / "売上.csv") as csv:
        csv.replace(sales())
    address_rows = [
        {"支店": "東京", "宛先": "tokyo@example.co.jp"},
        {"支店": "大阪", "宛先": "osaka@example.co.jp"},
    ]
    with Excel(folder / "宛先.xlsx") as excel:
        excel.write("PY_宛先", "PY_T_宛先", Table(["支店", "宛先"], address_rows))

    with CSV(folder / "売上.csv", types={"数量": int, "金額": int}, read_only=True) as csv:
        table = csv.read()
    with Excel(folder / "宛先.xlsx", read_only=True) as excel:
        addresses = excel.read_table("PY_T_宛先").lookup("支店", "宛先")
    with FakeOutlook() as outlook:
        for branch, group in table.group_by("支店").items():
            path = folder / f"売上_{branch}.xlsx"
            with Excel(path) as excel:
                excel.write("PY_売上", "PY_T_売上", group)
            outlook.save_draft(addresses[branch], f"{branch} 売上", "ご確認ください。", [path])
        return outlook.sent


def refresh_and_protect(folder: Path) -> tuple[list, list]:
    """Excel（Power Query）→ パスワード付き保存 → Outlook: 更新して、鍵を付けて送る用意をする。

    >>> refresh_and_protect(folder)
    (['更新', '保存', ('顧客_送付用.xlsx', True)], ['顧客_送付用.xlsx'])
    """
    # 実際には Credentials("customer_file").read_password で読む
    read_password = "見本"
    path = folder / "顧客_送付用.xlsx"
    with FakeExcelCOM() as book:
        book.refresh_all()
        book.save()
        book.save_as(path, read_pw=read_password)
    with FakeOutlook() as outlook:
        outlook.save_draft("aoki@example.co.jp", "顧客一覧", "パスワードは別途。", [path])
    return book.sent, outlook.sent[0][2]


# ━━ 受け取って、登録する ━━


def mail_notice_to_excel(folder: Path) -> str:
    """Outlook → CSV → Excel: 連絡のメールが届いていたら、その日のファイルを取り込む。

    >>> mail_notice_to_excel(folder)
    '5 件を取り込みました'
    """
    with CSV(folder / f"売上_{TODAY:%Y%m%d}.csv") as csv:
        csv.replace(sales())
    with FakeOutlook([mail("【連絡】売上データを置きました")]) as outlook:
        if next(outlook.read_messages("売上データ", days=1), None) is None:
            return "連絡のメールがまだ届いていません"
    with CSV(find_dated_file(folder, "売上.csv", for_date=TODAY), read_only=True) as csv:
        table = csv.read()
    with Excel(folder / "台帳.xlsx") as excel:
        excel.write("PY_売上", "PY_T_売上", table)
    return f"{len(table)} 件を取り込みました"


def mail_to_salesforce_tasks(folder: Path) -> list[int]:
    """Outlook → Salesforce: 届いたメールから ToDo を作る。2 回目は作らない。

    >>> mail_to_salesforce_tasks(folder)
    [2, 0]
    """
    messages = [mail("【依頼】住所の確認"), mail("【依頼】請求書の再発行"), mail("お知らせ")]
    counts = []
    for _ in range(2):
        state = State(folder / "state.ini")
        done = state.get("DONE_MAILS", [])
        with FakeOutlook(messages) as outlook, FakeSalesforce() as sf:
            new = {
                f"{message.received_at:%Y%m%d%H%M%S} {message.subject}": message
                for message in outlook.read_messages("【依頼】")
            }
            new = {key: message for key, message in new.items() if key not in done}
            sf.insert_many(
                "Task",
                [{"Subject": m.subject, "Description": m.body} for m in new.values()],
            )
        # 作り終えてから覚える。先に覚えると、途中で止まった分が作られないまま残る
        state.set("DONE_MAILS", [*done, *new])
        counts.append(len(new))
    return counts


def csv_to_salesforce_with_result(folder: Path) -> tuple[list[str], list]:
    """CSV → Salesforce → Excel → Teams: 登録し、作れなかった行の理由を一覧に残す。

    >>> csv_to_salesforce_with_result(folder)
    (['', 'Name は必須です'], [('顧客の登録', '作成 1 件 / 失敗 1 件')])
    """
    with CSV(folder / "顧客.csv", columns=["コード", "顧客名"]) as csv:
        csv.append([{"コード": "1001", "顧客名": "青木商店"}, {"コード": "1002", "顧客名": ""}])
    with CSV(folder / "顧客.csv", read_only=True) as csv:
        table = csv.read()

    records = table.rename({"コード": "Code__c", "顧客名": "Name"})
    errors: dict[int, str] = {}
    with FakeSalesforce() as sf:
        try:
            record_ids = sf.insert_many("Account", records)
        except SalesforceInsertError as error:
            # 作れた行は Salesforce に残っているので、その Id も結果に書く
            record_ids, errors = error.record_ids, dict(error.failures)
    rows = [
        {**row, "SalesforceID": record_id, "エラー": errors.get(index, "")}
        for index, (row, record_id) in enumerate(zip(table, record_ids, strict=True))
    ]
    result = Table([*table.columns, "SalesforceID", "エラー"], rows)
    with Excel(folder / "登録結果.xlsx") as excel:
        excel.write("PY_結果", "PY_T_結果", result)
    teams = FakeTeams()
    teams.send("顧客の登録", f"作成 {len(rows) - len(errors)} 件 / 失敗 {len(errors)} 件")
    return result.column("エラー"), teams.sent


def excel_input_to_salesforce(folder: Path) -> tuple[list, list[str]]:
    """Excel → Salesforce → Excel: 人が「対象」に付けた行だけ更新し、済みの印を書き戻す。

    >>> excel_input_to_salesforce(folder)
    ([('Account', '001A', {'Phone': '000-1'})], ['済', ''])
    """
    path = folder / "更新依頼.xlsx"
    requests = [
        {"Id": "001A", "電話": "000-1", "対象": "○", "結果": ""},
        {"Id": "001B", "電話": "000-2", "対象": "", "結果": ""},
    ]
    with Excel(path) as excel:
        excel.write("PY_依頼", "PY_T_依頼", Table(["Id", "電話", "対象", "結果"], requests))

    with Excel(path) as excel, FakeSalesforce() as sf:
        table = excel.read_table("PY_T_依頼")
        rows = []
        for row in table:
            if row["対象"] == "○" and row["結果"] != "済":
                sf.update("Account", row["Id"], {"Phone": row["電話"]})
                row = {**row, "結果": "済"}
            rows.append(row)
        excel.replace_table("PY_T_依頼", rows)
        return sf.sent, excel.read_table("PY_T_依頼").column("結果")


def access_orders_to_salesforce() -> tuple[list, list[str]]:
    """Access + Salesforce → Salesforce: 親の Id を引いて明細を作り、Access を登録済みにする。

    >>> records, queries = access_orders_to_salesforce()
    >>> records[0], len(records), queries
    (('Order__c', {'Name': 'A001', 'Account__c': '001A'}), 2, ['QA_売上_登録済みにする'])
    """
    accounts = Table(["Id", "Code__c"], [{"Id": "001A", "Code__c": "1001"}])
    with FakeAccess({"Q_売上_未登録": sales()}) as access, FakeSalesforce(accounts) as sf:
        parent_ids = sf.query("SELECT Id, Code__c FROM Account").lookup("Code__c", "Id")
        records = [
            {"Name": row["注文番号"], "Account__c": parent_ids[normalize(row["顧客ID"])]}
            for row in access.read_table("Q_売上_未登録")
            if normalize(row["顧客ID"]) in parent_ids
        ]
        # 失敗した行があると例外で止まり、Access は未登録のまま残る
        sf.insert_many("Order__c", records)
        access.run_query("QA_売上_登録済みにする")
        return sf.sent, access.sent


# ━━ 比べて、知らせる ━━


def notify_salesforce_changes(folder: Path) -> list:
    """Salesforce → CSV → Teams: 前回の控えと比べ、変わったときだけ知らせる。

    >>> notify_salesforce_changes(folder)
    [('顧客が変わりました', '追加 1 件 / 削除 0 件 / 変更 1 か所')]
    """
    columns = ["Id", "Name"]
    before = Table(columns, [{"Id": "001A", "Name": "青木"}])
    after = Table(columns, [{"Id": "001A", "Name": "青木商店"}, {"Id": "001B", "Name": "井上"}])
    path = folder / "前回.csv"
    with CSV(path) as csv:
        csv.replace(before)

    teams = FakeTeams()
    with FakeSalesforce(after) as sf, CSV(path) as csv:
        current = sf.query("SELECT Id, Name FROM Account")
        diff = csv.read().diff(current, key="Id")
        if len(diff.added) or len(diff.removed) or len(diff.changed):
            teams.send(
                "顧客が変わりました",
                f"追加 {len(diff.added)} 件 / 削除 {len(diff.removed)} 件 / "
                f"変更 {len(diff.changed)} か所",
            )
        csv.replace(current)
    return teams.sent


def compare_three_sources(folder: Path) -> list[dict]:
    """Access + Salesforce + CSV → Excel: 同じ顧客がどこにあるかを 1 枚の表にする。

    >>> for row in compare_three_sources(folder): print(row)
    {'コード': '1001', 'Access': '○', 'Salesforce': '○', 'CSV': '○'}
    {'コード': '1002', 'Access': '○', 'Salesforce': '', 'CSV': '○'}
    {'コード': '1003', 'Access': '○', 'Salesforce': '', 'CSV': '○'}
    {'コード': '1004', 'Access': '○', 'Salesforce': '', 'CSV': ''}
    {'コード': '1009', 'Access': '', 'Salesforce': '', 'CSV': '○'}
    """
    with CSV(folder / "売上.csv") as csv:
        csv.replace(sales())
    accounts = Table(["Code__c"], [{"Code__c": "1001"}])
    with (
        FakeAccess({"TM_顧客": customers()}) as access,
        FakeSalesforce(accounts) as sf,
        CSV(folder / "売上.csv", read_only=True) as csv,
    ):
        columns = {
            "Access": access.read_table("TM_顧客").column("ID"),
            "Salesforce": sf.query("SELECT Code__c FROM Account").column("Code__c"),
            "CSV": csv.read().column("顧客ID"),
        }
    # 数値の 1001 と文字の "1001" を同じものとして比べる
    codes = {name: {normalize(value) for value in values} for name, values in columns.items()}
    rows = [
        {"コード": code, **{name: "○" if code in found else "" for name, found in codes.items()}}
        for code in sorted(set().union(*codes.values()))
    ]
    with Excel(folder / "照合.xlsx") as excel:
        excel.write("PY_照合", "PY_T_照合", Table(["コード", *codes], rows))
    return rows


# ━━ 動かし方 ━━


def notify_failure(folder: Path) -> list:
    """CSV → Teams: 途中で止まったら、理由を Teams に知らせる。

    >>> notify_failure(folder)
    ['売上の取り込み 失敗']
    """
    teams = FakeTeams()
    try:
        with CSV(folder / "無いファイル.csv", read_only=True) as csv:
            csv.read()
    except ComkenError as error:
        teams.send("売上の取り込み 失敗", str(error), color=CardColor.RED)
        # 実際には、ここで raise して実行を失敗で終わらせる
    return [title for title, _ in teams.sent]


def resume_from_failed_branch(folder: Path) -> list[str]:
    """Excel → Box → State: 置き終えた支店を覚え、やり直しは残りだけにする。

    >>> resume_from_failed_branch(folder)
    ['大阪.xlsx']
    """
    state = State(folder / "state.ini")
    # 前回、東京を置いたところで止まった
    state.set("DONE_BRANCHES", ["東京"])
    done = state.get("DONE_BRANCHES", [])
    with FakeBox() as box:
        for branch, group in sales().group_by("支店").items():
            if branch in done:
                continue
            path = folder / f"{branch}.xlsx"
            with Excel(path) as excel:
                excel.write("PY_売上", "PY_T_売上", group)
            box.upload(path, [])
            done = [*done, branch]
            state.set("DONE_BRANCHES", done)
        return box.sent


def dry_run_whole_flow(folder: Path) -> list[str]:
    """CSV → Excel → Teams: dry-run で、書き込みも送信もせずに通す。

    >>> dry_run_whole_flow(folder)
    ['売上.csv']
    """
    with CSV(folder / "売上.csv") as csv:
        csv.replace(sales())
    # dry-run の中では、本物の TeamsNotifier も送らずにログだけ出す
    with comken.dry_run():
        with CSV(folder / "売上.csv", read_only=True) as csv:
            table = csv.read()
        with Excel(folder / "売上.xlsx") as excel:
            excel.write("PY_売上", "PY_T_売上", table)
        TeamsNotifier("https://example.invalid/").send("売上の取り込み 完了", f"{len(table)} 件")
    return sorted(path.name for path in folder.iterdir())
