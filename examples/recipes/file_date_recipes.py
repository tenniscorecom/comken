"""ファイルの整理・日付と営業日・前回の続き。"""

from datetime import date, timedelta
from pathlib import Path

from comken.core.dates import (
    count_workdays,
    date_in_name,
    fiscal_year,
    is_workday,
    last_workday,
    month_end,
    month_start,
    nth_workday,
    workday,
    workday_on_or_before,
)
from comken.core.files import copy_file, find_dated_file, move_file, zip_files
from comken.core.state import State
from comken.core.table import Table
from comken.core.wait import wait_until_stable
from examples.recipes.sample_data import sales


def _touch(folder: Path, *names: str) -> None:
    """見本のファイルを作る。"""
    for name in names:
        (folder / name).write_text("見本", encoding="utf-8")


# ━━ ファイル ━━


def find_file_of_the_day(folder: Path) -> str:
    """名前に日付が入ったファイルから、その日の分を探す。

    >>> find_file_of_the_day(folder)
    '売上_20261225.csv'
    """
    _touch(folder, "売上_20261224.csv", "売上_20261225.csv")
    return find_dated_file(folder, "売上.csv", for_date=date(2026, 12, 25)).name


def find_latest_dated_file(folder: Path) -> str:
    """名前の日付が一番新しいファイルを探す。

    >>> find_latest_dated_file(folder)
    '売上_20261225.csv'
    """
    _touch(folder, "売上_20261225.csv", "売上_20261201.csv", "メモ.csv")
    dated = [path for path in folder.glob("*.csv") if date_in_name(path.name)]
    return max(dated, key=lambda path: str(date_in_name(path.name))).name


def move_processed_files(folder: Path) -> list[str]:
    """処理が終わったファイルを「済」フォルダへ移す。

    >>> move_processed_files(folder)
    ['a.csv', 'b.csv']
    """
    _touch(folder, "a.csv", "b.csv")
    done = folder / "済"
    done.mkdir()
    for path in sorted(folder.glob("*.csv")):
        # 他のシステムが書いている途中のファイルを動かさない
        move_file(wait_until_stable(path), done)
    return sorted(path.name for path in done.iterdir())


def backup_before_change(folder: Path) -> str:
    """直す前に、日付を付けた控えを取る。

    >>> backup_before_change(folder)
    '台帳_20261225.xlsx'
    """
    _touch(folder, "台帳.xlsx")
    source = folder / "台帳.xlsx"
    return copy_file(source, folder / f"{source.stem}_{date(2026, 12, 25):%Y%m%d}.xlsx").name


def zip_files_of_month(folder: Path) -> str:
    """名前の日付が 11 月のファイルを、1 つの zip にまとめる。

    >>> zip_files_of_month(folder)
    '202611.zip'
    """
    _touch(folder, "日報_20261101.txt", "日報_20261130.txt", "日報_20261201.txt")
    start, end = month_start(date(2026, 11, 15)), month_end(date(2026, 11, 15))
    targets = [
        path
        for path in folder.glob("*.txt")
        if (day := date_in_name(path.name)) and start <= day <= end
    ]
    return zip_files(targets, folder / f"{start:%Y%m}.zip").name


# ━━ 日付と営業日 ━━


def previous_workday() -> date:
    """前の営業日を出す（月曜に動かすと金曜になる）。

    >>> previous_workday()
    datetime.date(2026, 12, 18)
    """
    return workday(date(2026, 12, 21), -1)


def payment_date() -> date:
    """翌月末に払う。休みなら前の営業日にする。

    >>> payment_date()
    datetime.date(2027, 1, 29)
    """
    next_month = month_end(date(2026, 12, 25)) + timedelta(days=1)
    return workday_on_or_before(month_end(next_month))


def is_monthly_run_day() -> bool:
    """今日が、月の処理をする第 3 営業日か。

    >>> is_monthly_run_day()
    True
    """
    today = date(2026, 12, 3)
    return today == nth_workday(today, 3)


def list_workdays_of_month() -> int:
    """月の営業日を全部並べる。

    >>> list_workdays_of_month()
    20
    """
    day, end, days = date(2026, 12, 1), month_end(date(2026, 12, 1)), []
    while day <= end:
        if is_workday(day):
            days.append(day)
        day += timedelta(days=1)
    return len(days)


def remaining_workdays() -> int:
    """今日から月末までに、営業日が何日残っているか。

    >>> remaining_workdays()
    2
    """
    today = date(2026, 12, 25)
    return count_workdays(today, last_workday(today))


def sum_by_fiscal_year() -> dict[int, int]:
    """年度（4 月始まり）ごとに合計する。

    >>> sum_by_fiscal_year()
    {2025: 100, 2026: 500}
    """
    rows = [
        {"日付": date(2026, 3, 31), "金額": 100},
        {"日付": date(2026, 4, 1), "金額": 200},
        {"日付": date(2027, 3, 31), "金額": 300},
    ]
    totals: dict[int, int] = {}
    for row in Table(["日付", "金額"], rows):
        year = fiscal_year(row["日付"])
        totals[year] = totals.get(year, 0) + row["金額"]
    return totals


# ━━ 前回の続き ━━


def process_only_new_rows(folder: Path) -> list[int]:
    """前回の続きから処理する（2 回目は 0 件になる）。

    >>> process_only_new_rows(folder)
    [5, 0]
    """
    counts = []
    for _ in range(2):
        state = State(folder / "state.ini")
        last_number = state.get("LAST_ORDER", "")
        new_rows = sales().filter(lambda row, last=last_number: row["注文番号"] > last)
        if len(new_rows):
            state.set("LAST_ORDER", max(new_rows.column("注文番号")))
        counts.append(len(new_rows))
    return counts


def skip_processed_files(folder: Path) -> list[str]:
    """処理したファイルの名前を覚えておき、次は飛ばす。

    >>> skip_processed_files(folder)
    ['b.csv']
    """
    _touch(folder, "a.csv", "b.csv")
    state = State(folder / "state.ini")
    state.set("DONE_FILES", ["a.csv"])
    done = set(state.get("DONE_FILES", []))
    new_files = sorted(path.name for path in folder.glob("*.csv") if path.name not in done)
    state.set("DONE_FILES", sorted(done | set(new_files)))
    return new_files
