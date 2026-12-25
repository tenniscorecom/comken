"""pandas での分析（pandas が入っている PC だけ）。"""

from pathlib import Path

import pandas as pd

from comken.core.table import Table
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel
from examples.recipes.sample_data import customers, sales


def summarize_by_group() -> Table:
    """支店ごとに、件数・合計・平均を一度に出す。

    >>> summarize_by_group()[0]
    {'支店': '大阪', '件数': 2, '合計': 1400, '平均': 700.0}
    """
    df = sales().to_dataframe()
    summary = df.groupby("支店")["金額"].agg(件数="count", 合計="sum", 平均="mean")
    return Table.from_dataframe(summary.reset_index())


def pivot_with_totals() -> Table:
    """支店 × 商品の表を、合計の行と列付きで作る。

    >>> pivot_with_totals()[2]
    {'支店': '合計', 'ぶどう': 900, 'みかん': 600, 'りんご': 900, '合計': 2400}
    """
    df = sales().to_dataframe()
    table = df.pivot_table(
        index="支店",
        columns="商品",
        values="金額",
        aggfunc="sum",
        fill_value=0,
        margins=True,
        margins_name="合計",
    )
    return Table.from_dataframe(table.reset_index())


def rank_in_group() -> Table:
    """支店の中での金額の順位を付ける。

    >>> rank_in_group().column("順位")
    [2, 2, 3, 1, 1]
    """
    df = sales().to_dataframe()
    df["順位"] = df.groupby("支店")["金額"].rank(ascending=False).astype(int)
    return Table.from_dataframe(df)


def share_of_total() -> list[float]:
    """全体に占める割合（%）を出す。

    >>> share_of_total()
    [12.5, 20.8, 4.2, 25.0, 37.5]
    """
    df = sales().to_dataframe()
    df["割合"] = (df["金額"] / df["金額"].sum() * 100).round(1)
    return Table.from_dataframe(df).column("割合")


def sum_by_day_including_empty_days() -> Table:
    """日ごとの合計を、売上の無い日も 0 で埋めて並べる。

    >>> sum_by_day_including_empty_days().column("金額")
    [800, 100, 600, 0, 900]
    """
    df = sales().to_dataframe()
    df["日付"] = pd.to_datetime(df["日付"])
    daily = df.set_index("日付")["金額"].resample("D").sum()
    return Table.from_dataframe(daily.reset_index())


def compare_with_previous_row() -> list[float | str]:
    """前の行との差を出す（最初の行は空欄になる）。

    >>> compare_with_previous_row()
    ['', 200.0, -400.0, 500.0, 300.0]
    """
    df = sales().to_dataframe()
    df["前との差"] = df["金額"].diff()
    return Table.from_dataframe(df).column("前との差")


def bin_amounts() -> dict:
    """金額を段階に分けて、件数を数える。

    >>> bin_amounts()
    {'小': 2, '中': 2, '大': 1}
    """
    df = sales().to_dataframe()
    df["段階"] = pd.cut(df["金額"], [0, 300, 600, 1000], labels=["小", "中", "大"]).astype(str)
    return df["段階"].value_counts().reindex(["小", "中", "大"]).to_dict()


def average_with_blanks() -> float:
    """空欄のある列の平均を出す（空欄は数えない）。

    >>> average_with_blanks()
    15.0
    """
    table = Table(["点数"], [{"点数": 10}, {"点数": ""}, {"点数": 20}])
    return float(pd.to_numeric(table.to_dataframe()["点数"]).mean())


def unpivot() -> Table:
    """月が横に並んだ表を、縦の表にする。

    >>> unpivot().to_rows()[:2]
    [{'支店': '東京', '月': '11月', '金額': 1}, {'支店': '東京', '月': '12月', '金額': 2}]
    """
    table = Table(["支店", "11月", "12月"], [{"支店": "東京", "11月": 1, "12月": 2}])
    df = table.to_dataframe().melt(id_vars="支店", var_name="月", value_name="金額")
    return Table.from_dataframe(df)


def left_join_with_string_keys() -> list[str]:
    """マスタの列を付ける。キーは comken でそろえてから渡す。

    >>> left_join_with_string_keys()
    ['青木商店', '井上商事', '青木商店', '上田物産', '']
    """
    # 文字の "1001" と数の 1001 は、そのままでは結合できない
    master = customers().map_column("ID", str).to_dataframe()
    df = sales().to_dataframe().merge(master, how="left", left_on="顧客ID", right_on="ID")
    return Table.from_dataframe(df).column("顧客名")


def analyze_csv_to_excel(folder: Path) -> int:
    """CSV を読んで pandas で集計し、Excel に書く。

    >>> analyze_csv_to_excel(folder)
    3
    """
    with CSV(folder / "売上.csv") as csv:
        csv.replace(sales())
    # 先頭の 0 が消えないよう、読むのは comken に任せて、数にする列だけ指定する
    with CSV(folder / "売上.csv", types={"金額": int}, read_only=True) as csv:
        df = csv.read().to_dataframe()
    summary = Table.from_dataframe(df.groupby("商品")["金額"].sum().reset_index())
    with Excel(folder / "集計.xlsx") as excel:
        excel.write("PY_集計", "PY_T_集計", summary)
    return len(summary)


def keep_integers_after_merge() -> list[int | str]:
    """結合で 5.0 になった整数を、戻すときに整数にする。

    >>> keep_integers_after_merge()
    [5, '']
    """
    left = pd.DataFrame({"品番": ["P1", "P2"]})
    right = pd.DataFrame({"品番": ["P1"], "在庫": [5]})
    df = left.merge(right, how="left", on="品番")
    to_int = {"在庫": lambda value: "" if value == "" else int(value)}
    return Table.from_dataframe(df, types=to_int).column("在庫")
