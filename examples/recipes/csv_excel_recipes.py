"""CSV と Excel の読み書き・変換・まとめ。"""

from collections import Counter
from datetime import date
from pathlib import Path

import comken
from comken.core.dates import parse_cell_date
from comken.core.table import Table
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel
from examples.recipes.sample_data import customers, sales


def _write_csv(path: Path, table: Table) -> Path:
    """見本の CSV を作る。"""
    with CSV(path) as csv:
        csv.replace(table)
    return path


def _write_excel(path: Path, table: Table) -> Path:
    """見本の Excel を作る。"""
    with Excel(path) as excel:
        excel.write("PY_データ", "PY_T_データ", table)
    return path


# ━━ CSV ━━


def read_csv_as_numbers(folder: Path) -> int:
    """CSV の金額を数として読む（何も書かなければ全部文字になる）。

    >>> read_csv_as_numbers(folder)
    2400
    """
    path = _write_csv(folder / "売上.csv", sales())
    with CSV(path, types={"金額": int}, read_only=True) as csv:
        table = csv.read()
    return sum(table.column("金額"))


def read_csv_without_header(folder: Path) -> list[dict]:
    """見出しの無い CSV を読む。

    >>> read_csv_without_header(folder)
    [{'ID': '001', '氏名': '山田'}]
    """
    path = folder / "見出しなし.csv"
    path.write_text("001,山田\n", encoding="utf-8")
    with CSV(path, columns=["ID", "氏名"], read_only=True) as csv:
        return csv.read().to_rows()


def filter_csv_to_new_csv(folder: Path) -> int:
    """CSV から条件に合う行だけを、別の CSV に書く。

    >>> filter_csv_to_new_csv(folder)
    3
    """
    source = _write_csv(folder / "売上.csv", sales())
    with CSV(source, read_only=True) as csv:
        table = csv.read().filter(lambda row: row["支店"] == "東京")
    with CSV(folder / "東京.csv") as csv:
        csv.replace(table)
    return len(table)


def update_csv_in_place(folder: Path) -> list[str]:
    """CSV を読んで直し、同じファイルに書き戻す。

    >>> update_csv_in_place(folder)
    ['東日本', '西日本', '東日本', '西日本']
    """
    path = _write_csv(folder / "顧客.csv", customers())
    with CSV(path) as csv:
        csv.replace(csv.read().map_column("地区", lambda value: f"{value}日本"))
    with CSV(path, read_only=True) as csv:
        return csv.read().column("地区")


def append_history(folder: Path) -> int:
    """実行の記録を CSV の末尾に足す（ファイルが無ければ作る）。

    >>> append_history(folder)
    2
    """
    path = folder / "履歴.csv"
    for result in ("成功", "失敗"):
        with CSV(path, columns=["日付", "結果"]) as csv:
            csv.append({"日付": "2026-12-25", "結果": result})
    with CSV(path, read_only=True) as csv:
        return len(csv.read())


def merge_csv_files(folder: Path) -> int:
    """フォルダの中の CSV を全部つないで 1 つにする。

    >>> merge_csv_files(folder)
    10
    """
    for month in (11, 12):
        _write_csv(folder / f"売上_{month}月.csv", sales())
    tables = []
    for path in sorted(folder.glob("売上_*.csv")):
        with CSV(path, read_only=True) as csv:
            tables.append(csv.read())
    merged = tables[0].concat(*tables[1:])
    with CSV(folder / "まとめ.csv") as csv:
        csv.replace(merged)
    return len(merged)


def split_csv_by_group(folder: Path) -> list[str]:
    """支店ごとに CSV を分ける。

    >>> split_csv_by_group(folder)
    ['売上_大阪.csv', '売上_東京.csv']
    """
    for branch, group in sales().group_by("支店").items():
        with CSV(folder / f"売上_{branch}.csv") as csv:
            csv.replace(group)
    return sorted(path.name for path in folder.glob("売上_*.csv"))


def write_csv_for_old_system(folder: Path) -> str:
    """Shift_JIS（CP932）しか読めないシステム向けに書く。

    >>> write_csv_for_old_system(folder)
    'ID,顧客名,地区'
    """
    path = folder / "連携.csv"
    with CSV(path, encoding="cp932") as csv:
        csv.replace(customers())
    return path.read_text(encoding="cp932").splitlines()[0]


def aggregate_large_csv(folder: Path) -> dict[str, int]:
    """大きな CSV を、メモリに載せずに 1 行ずつ集計する。

    >>> aggregate_large_csv(folder)
    {'東京': 1000, '大阪': 1400}
    """
    path = _write_csv(folder / "大きい売上.csv", sales())
    totals: Counter[str] = Counter()
    with CSV(path, read_only=True) as csv:
        for row in csv.iter_rows():
            totals[row["支店"]] += int(row["金額"])
    return dict(totals)


def compare_two_csv_files(folder: Path) -> tuple[int, int]:
    """昨日と今日の CSV を比べて、増えた行・減った行を数える。

    >>> compare_two_csv_files(folder)
    (1, 0)
    """
    today_rows = [*customers().to_rows(), {"ID": 1005, "顧客名": "大野屋", "地区": "東"}]
    old_path = _write_csv(folder / "昨日.csv", customers())
    new_path = _write_csv(folder / "今日.csv", Table(customers().columns, today_rows))
    with CSV(old_path, read_only=True) as old, CSV(new_path, read_only=True) as new:
        result = old.read().diff(new.read(), key="ID")
    return len(result.added), len(result.removed)


def filter_csv_by_date(folder: Path) -> list[str]:
    """日付の列で期間を絞る。

    >>> filter_csv_by_date(folder)
    ['A003', 'A004']
    """
    path = _write_csv(folder / "売上.csv", sales())
    with CSV(path, types={"日付": parse_cell_date}, read_only=True) as csv:
        table = csv.read()
    start, end = date(2026, 12, 2), date(2026, 12, 3)
    return table.filter(lambda row: start <= row["日付"] <= end).column("注文番号")


def try_without_writing(folder: Path) -> bool:
    """dry-run で、書き込まずに流れだけ確かめる。

    >>> try_without_writing(folder)
    False
    """
    path = folder / "試し.csv"
    with comken.dry_run(), CSV(path) as csv:
        csv.replace(customers())
    return path.exists()


# ━━ CSV と Excel ━━


def csv_to_excel(folder: Path) -> int:
    """CSV を Excel のテーブルにする。

    >>> csv_to_excel(folder)
    5
    """
    source = _write_csv(folder / "売上.csv", sales())
    with CSV(source, types={"数量": int, "金額": int}, read_only=True) as csv:
        table = csv.read()
    with Excel(folder / "売上.xlsx") as excel:
        excel.write("PY_売上", "PY_T_売上", table)
    return len(table)


def excel_to_csv(folder: Path) -> str:
    """Excel のテーブルを CSV にする。

    >>> excel_to_csv(folder)
    '1001,青木商店,東'
    """
    source = _write_excel(folder / "顧客.xlsx", customers())
    with Excel(source, read_only=True) as excel, CSV(folder / "顧客.csv") as csv:
        csv.replace(excel.read_table("PY_T_データ"))
    return (folder / "顧客.csv").read_text(encoding="utf-8-sig").splitlines()[1]


def add_excel_master_to_csv(folder: Path) -> list[str]:
    """CSV の明細に、Excel のマスタの列を付けて Excel に書く。

    >>> add_excel_master_to_csv(folder)
    ['青木商店', '井上商事', '青木商店', '上田物産']
    """
    csv_path = _write_csv(folder / "売上.csv", sales())
    master_path = _write_excel(folder / "顧客.xlsx", customers())
    with CSV(csv_path, read_only=True) as csv, Excel(master_path, read_only=True) as excel:
        result = csv.read().match(excel.read_table("PY_T_データ"), key="顧客ID", other_key="ID")
    with Excel(folder / "売上_顧客名付き.xlsx") as excel:
        excel.write("PY_売上", "PY_T_売上", result.matched)
    return result.matched.column("顧客名")


def transfer_csv_to_excel(folder: Path) -> list[str]:
    """CSV の値を、Excel のテーブルの同じ ID の行に転記する。

    >>> transfer_csv_to_excel(folder)
    ['東', '北', '東', '西']
    """
    book = _write_excel(folder / "顧客.xlsx", customers())
    changed = Table(["顧客番号", "新地区"], [{"顧客番号": "1002", "新地区": "北"}])
    with Excel(book) as excel:
        result = excel.read_table("PY_T_データ").transfer_from(
            changed, mapping={"新地区": "地区"}, read_key="顧客番号", write_key="ID"
        )
        excel.replace_table("PY_T_データ", result.table)
    return result.table.column("地区")


def append_new_rows_to_excel(folder: Path) -> int:
    """Excel にまだ無い ID の行だけを、末尾に足す。

    >>> append_new_rows_to_excel(folder)
    5
    """
    book = _write_excel(folder / "顧客.xlsx", customers())
    rows = [
        {"ID": 1004, "顧客名": "江口堂", "地区": "西"},
        {"ID": 1005, "顧客名": "大野屋", "地区": "東"},
    ]
    with Excel(book) as excel:
        diff = excel.read_table("PY_T_データ").diff(Table(customers().columns, rows), key="ID")
        excel.append_table("PY_T_データ", diff.added)
        return len(excel.read_table("PY_T_データ"))


# ━━ Excel ━━


def write_sheet_per_group(folder: Path) -> list[str]:
    """支店ごとにシートを分けて書く。

    >>> write_sheet_per_group(folder)
    ['PY_大阪', 'PY_東京']
    """
    with Excel(folder / "支店別.xlsx") as excel:
        for branch, group in sales().group_by("支店").items():
            excel.write(f"PY_{branch}", f"PY_T_{branch}", group)
        return sorted(name for name in excel.list_sheets() if name.startswith("PY_"))


def write_two_tables(folder: Path) -> tuple[int, int]:
    """1 つのブックに、明細と集計の 2 つの表を書く。

    >>> write_two_tables(folder)
    (5, 2)
    """
    groups = sales().group_by("支店")
    summary = Table(["支店", "件数"], [{"支店": k, "件数": len(v)} for k, v in groups.items()])
    with Excel(folder / "報告.xlsx") as excel:
        excel.write("PY_明細", "PY_T_明細", sales())
        excel.write("PY_集計", "PY_T_集計", summary)
        return len(excel.read_table("PY_T_明細")), len(excel.read_table("PY_T_集計"))


def merge_excel_files(folder: Path) -> Table:
    """複数のブックの表をつなぎ、どのファイルの行かを列に残す。

    >>> merge_excel_files(folder).column("ファイル")
    ['東.xlsx', '東.xlsx', '西.xlsx', '西.xlsx']
    """
    for area, group in customers().group_by("地区").items():
        _write_excel(folder / f"{area}.xlsx", group)
    tables = []
    for path in sorted(folder.glob("*.xlsx")):
        with Excel(path, read_only=True) as excel:
            table = excel.read_table("PY_T_データ")
        tables.append(table.add_column("ファイル", [path.name] * len(table)))
    return tables[0].concat(*tables[1:])


def read_sheet_with_title_row(folder: Path) -> list[dict]:
    """1 行目が題名で、2 行目が見出しのシートを読む。

    >>> read_sheet_with_title_row(folder)
    [{'品番': 'P1', '在庫': 5}]
    """
    path = folder / "在庫.xlsx"
    with Excel(path) as excel:
        sheet = excel.create_sheet("在庫")
        sheet.write_range("A1:B3", [["在庫表", ""], ["品番", "在庫"], ["P1", 5]])
    with Excel(path, read_only=True) as excel:
        return excel.read("在庫", header_row=2).to_rows()


def read_one_cell(folder: Path) -> str:
    """決まったセルの値を 1 つ読む。

    >>> read_one_cell(folder)
    '青木商店'
    """
    path = _write_excel(folder / "顧客.xlsx", customers())
    with Excel(path, read_only=True) as excel:
        return excel.sheet("PY_データ").read_value("B2")


def highlight_large_amounts(folder: Path) -> list[int]:
    """金額が 600 以上の行に色を付ける。

    >>> highlight_large_amounts(folder)
    [5, 6]
    """
    colored = []
    with Excel(folder / "売上.xlsx") as excel:
        excel.write("PY_売上", "PY_T_売上", sales())
        sheet = excel.sheet("PY_売上")
        # 見出しが 1 行目なので、データは 2 行目から
        for row_number, row in enumerate(sales(), 2):
            if row["金額"] >= 600:
                sheet.set_background(f"G{row_number}", "FFF2CC")
                colored.append(row_number)
    return colored


def format_amount_column(folder: Path) -> str:
    """金額の列を「1,200」の形で見せる（値は数のまま）。

    >>> format_amount_column(folder)
    'G2:G6'
    """
    table = sales()
    with Excel(folder / "売上.xlsx") as excel:
        excel.write("PY_売上", "PY_T_売上", table)
        cells = f"G2:G{len(table) + 1}"
        for row_number in range(2, len(table) + 2):
            excel.sheet("PY_売上").format(f"G{row_number}", number_format="#,##0")
    return cells


def mark_changed_rows(folder: Path) -> list[str]:
    """2 つの表の差分を「追加」「削除」「変更」の一覧にして Excel に書く。

    >>> mark_changed_rows(folder)
    ['追加 1005', '削除 1004', '変更 1002']
    """
    before = customers()
    after = before.filter(lambda row: row["ID"] != 1004)
    after = Table(
        after.columns, [{**r, "地区": "北"} if r["ID"] == 1002 else r for r in after]
    ).append({"ID": 1005, "顧客名": "大野屋", "地区": "東"})
    diff = before.diff(after, key="ID")
    rows = [{"区分": "追加", "ID": key} for key in diff.added.column("ID")]
    rows += [{"区分": "削除", "ID": key} for key in diff.removed.column("ID")]
    rows += [{"区分": "変更", "ID": key} for key in dict.fromkeys(diff.changed.column("ID"))]
    with Excel(folder / "差分.xlsx") as excel:
        excel.write("PY_差分", "PY_T_差分", Table(["区分", "ID"], rows))
    return [f"{row['区分']} {row['ID']}" for row in rows]


def read_excel_dates(folder: Path) -> list[date | None]:
    """日付と文字が混ざった列を、日付にそろえて読む（日付でない値は None になる）。

    >>> read_excel_dates(folder)
    [datetime.date(2026, 12, 1), datetime.date(2026, 12, 2), None]
    """
    table = Table(["日付"], [{"日付": date(2026, 12, 1)}, {"日付": "2026/12/2"}, {"日付": "未定"}])
    path = _write_excel(folder / "予定.xlsx", table)
    with Excel(path, types={"日付": parse_cell_date}, read_only=True) as excel:
        return excel.read_table("PY_T_データ").column("日付")
