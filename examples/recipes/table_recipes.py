"""表（``Table``）の加工・集計・突き合わせ。"""

from collections import Counter

from comken.core.table import Table
from comken.core.text import normalize, zero_pad
from examples.recipes.sample_data import customers, sales

# ━━ 行と列を選ぶ ━━


def filter_rows() -> Table:
    """条件に合う行だけにする。

    >>> filter_rows().column("注文番号")
    ['A001', 'A003', 'A004']
    """
    return sales().filter(lambda row: row["支店"] == "東京")


def filter_by_two_conditions() -> Table:
    """2 つの条件の両方に合う行だけにする。

    >>> filter_by_two_conditions().column("注文番号")
    ['A001', 'A004']
    """
    return sales().filter(lambda row: row["支店"] == "東京" and row["金額"] >= 300)


def filter_by_list() -> Table:
    """値が、決まった候補のどれかの行だけにする。

    >>> filter_by_list().column("注文番号")
    ['A002', 'A003', 'A005']
    """
    products = {"みかん", "ぶどう"}
    return sales().filter(lambda row: row["商品"] in products)


def split_by_condition() -> tuple[int, int]:
    """条件に合う行と、合わない行に分ける。

    >>> split_by_condition()
    (2, 3)
    """
    table = sales()
    large = table.filter(lambda row: row["金額"] >= 600)
    small = table.filter(lambda row: row["金額"] < 600)
    return len(large), len(small)


def select_and_reorder_columns() -> Table:
    """要る列だけを、好きな順に並べる。

    >>> select_and_reorder_columns()[0]
    {'支店': '東京', '注文番号': 'A001', '金額': 300}
    """
    return sales().select("支店", "注文番号", "金額")


def drop_columns() -> Table:
    """要らない列を外す。

    >>> drop_columns().columns
    ['注文番号', '日付', '支店', '商品', '金額']
    """
    table = sales()
    return table.select(*[name for name in table.columns if name not in {"顧客ID", "数量"}])


def rename_columns() -> Table:
    """列の名前を変える（ほかの列はそのまま残す）。

    >>> rename_columns().columns
    ['受注番号', '日付', '支店', '顧客ID', '商品', '数量', '売上']
    """
    return sales().rename({"注文番号": "受注番号", "金額": "売上"})


# ━━ 列を足す・値を直す ━━


def add_calculated_column() -> Table:
    """計算した列を足す。

    >>> add_calculated_column().column("単価")
    [150.0, 100.0, 100.0, 150.0, 900.0]
    """
    table = sales()
    rows = [{**row, "単価": row["金額"] / row["数量"]} for row in table]
    return Table([*table.columns, "単価"], rows)


def add_fixed_column() -> Table:
    """全部の行に同じ値の列を、先頭に足す。

    >>> add_fixed_column()[0]
    {'年度': 2026, 'ID': 1001, '顧客名': '青木商店', '地区': '東'}
    """
    table = customers()
    return Table(["年度", *table.columns], [{"年度": 2026, **row} for row in table])


def add_row_number() -> Table:
    """1 から始まる番号の列を足す。

    >>> add_row_number().column("No")
    [1, 2, 3, 4]
    """
    table = customers()
    rows = [{"No": number, **row} for number, row in enumerate(table, 1)]
    return Table(["No", *table.columns], rows)


def add_running_total() -> Table:
    """上から足していった累計の列を足す。

    >>> add_running_total().column("累計")
    [300, 800, 900, 1500, 2400]
    """
    table = sales()
    rows, total = [], 0
    for row in table:
        total += row["金額"]
        rows.append({**row, "累計": total})
    return Table([*table.columns, "累計"], rows)


def convert_comma_amount() -> list[int]:
    """「1,200」のような文字の金額を数にする。

    >>> convert_comma_amount()
    [1200, 300]
    """
    table = Table(["金額"], [{"金額": "1,200"}, {"金額": "300"}])
    return table.map_column("金額", lambda value: int(value.replace(",", ""))).column("金額")


def fill_blank_with_zero() -> list[int]:
    """空欄を 0 にする。

    >>> fill_blank_with_zero()
    [5, 0]
    """
    table = Table(["在庫"], [{"在庫": 5}, {"在庫": None}])
    return table.map_column("在庫", lambda value: 0 if value == "" else value).column("在庫")


def fill_blank_from_other_column() -> Table:
    """空欄を、同じ行の別の列の値で埋める。

    >>> fill_blank_from_other_column().column("送付先")
    ['倉庫', '本社']
    """
    table = Table(
        ["住所", "送付先"], [{"住所": "本社", "送付先": "倉庫"}, {"住所": "本社", "送付先": ""}]
    )
    return Table(table.columns, [{**row, "送付先": row["送付先"] or row["住所"]} for row in table])


def pad_id() -> list[str]:
    """番号を 0 で埋めて桁をそろえる。

    >>> pad_id()
    ['0000001001', '0000001002', '0000001003', '0000001004']
    """
    return customers().map_column("ID", lambda value: zero_pad(value, 10)).column("ID")


# ━━ 並べる・まとめる ━━


def sort_rows() -> list[str]:
    """支店ごとに、日付の順に並べる。

    >>> sort_rows()
    ['A002', 'A005', 'A001', 'A003', 'A004']
    """
    return sales().sort_by("支店", "日付").column("注文番号")


def take_top_rows() -> Table:
    """金額の大きい順に、上から 2 行を取る。

    >>> take_top_rows().column("注文番号")
    ['A005', 'A004']
    """
    table = sales().sort_by("金額", desc=True)
    return Table(table.columns, table.to_rows()[:2])


def list_distinct_values() -> list[str]:
    """列に出てくる値を、出てきた順に 1 つずつ並べる。

    >>> list_distinct_values()
    ['りんご', 'みかん', 'ぶどう']
    """
    return list(dict.fromkeys(sales().column("商品")))


def keep_first_of_duplicates() -> Table:
    """同じ顧客の行が何行もあるとき、最初の 1 行だけ残す。

    >>> keep_first_of_duplicates().column("注文番号")
    ['A001', 'A002', 'A004', 'A005']
    """
    return sales().drop_duplicates("顧客ID")


def keep_latest_of_duplicates() -> Table:
    """同じ顧客の行が何行もあるとき、日付が一番新しい行だけ残す。

    >>> keep_latest_of_duplicates().column("注文番号")
    ['A005', 'A004', 'A003', 'A002']
    """
    return sales().sort_by("日付", desc=True).drop_duplicates("顧客ID")


def find_duplicated_keys() -> list[str]:
    """2 行以上ある顧客 ID を調べる。

    >>> find_duplicated_keys()
    ['1001']
    """
    counts = Counter(sales().column("顧客ID"))
    return [customer_id for customer_id, count in counts.items() if count > 1]


def concat_tables() -> int:
    """同じ列の表を、いくつでも縦につなぐ。

    >>> concat_tables()
    15
    """
    first, *rest = [sales(), sales(), sales()]
    return len(first.concat(*rest))


# ━━ 集計する ━━


def sum_column() -> int:
    """列の合計を出す。

    >>> sum_column()
    2400
    """
    return sum(sales().column("金額"))


def count_by_group() -> dict[str, int]:
    """支店ごとの件数を数える。

    >>> count_by_group()
    {'東京': 3, '大阪': 2}
    """
    return dict(Counter(sales().column("支店")))


def sum_by_group() -> Table:
    """支店ごとの合計を表にする。

    >>> sum_by_group().to_rows()
    [{'支店': '東京', '合計': 1000}, {'支店': '大阪', '合計': 1400}]
    """
    groups = sales().group_by("支店")
    return Table(
        ["支店", "合計"],
        [{"支店": branch, "合計": sum(group.column("金額"))} for branch, group in groups.items()],
    )


def sum_by_two_columns() -> Table:
    """支店と商品の組ごとの合計を表にする。

    >>> sum_by_two_columns().to_rows()[0]
    {'支店': '東京', '商品': 'りんご', '合計': 900}
    """
    totals: Counter[tuple[str, str]] = Counter()
    for row in sales():
        totals[row["支店"], row["商品"]] += row["金額"]
    rows = [{"支店": key[0], "商品": key[1], "合計": total} for key, total in totals.items()]
    return Table(["支店", "商品", "合計"], rows)


def pivot() -> Table:
    """縦に支店、横に商品を並べた集計表にする。

    >>> pivot().to_rows()
    [{'支店': '東京', 'りんご': 900, 'みかん': 100}, {'支店': '大阪', 'りんご': 0, 'みかん': 500}]
    """
    products = ["りんご", "みかん"]
    rows = []
    for branch, group in sales().group_by("支店").items():
        totals = Counter(dict.fromkeys(products, 0))
        for row in group:
            totals[row["商品"]] += row["金額"]
        rows.append({"支店": branch, **{product: totals[product] for product in products}})
    return Table(["支店", *products], rows)


def split_hierarchical_table() -> list[dict]:
    """上の階層が最初の行にしか無く、小計が挟まる表を平らにする。

    >>> split_hierarchical_table()
    [{'支店': '東京', '商品': 'りんご', '金額': 1}, {'支店': '東京', '商品': 'みかん', '金額': 2}]
    """
    table = Table(
        ["支店", "商品", "金額"],
        [
            {"支店": "東京", "商品": "りんご", "金額": 1},
            {"支店": "", "商品": "みかん", "金額": 2},
            {"支店": "", "商品": "小計", "金額": 3},
        ],
    )
    return table.split_hierarchy(["支店", "商品"]).details.to_rows()


# ━━ 2 つの表を突き合わせる ━━


def add_master_value() -> Table:
    """マスタから値を引いて列を足す。無ければ「不明」にする。

    >>> add_master_value().column("顧客名")
    ['青木商店', '井上商事', '青木商店', '上田物産', '不明']
    """
    table = sales()
    names = customers().lookup("ID", "顧客名")
    rows = [{**row, "顧客名": names.get(normalize(row["顧客ID"]), "不明")} for row in table]
    return Table([*table.columns, "顧客名"], rows)


def join_master_columns() -> dict:
    """マスタの列を全部付ける（マスタにある行だけ）。

    >>> join_master_columns()["地区"]
    '東'
    """
    return sales().match(customers(), key="顧客ID", other_key="ID").matched[0]


def find_rows_missing_in_master() -> list[str]:
    """マスタに無い顧客の明細を探す。

    >>> find_rows_missing_in_master()
    ['A005']
    """
    result = sales().match(customers(), key="顧客ID", other_key="ID")
    return result.only_self.column("注文番号")


def find_customers_without_sales() -> list[str]:
    """売上が 1 件も無い顧客を探す。

    >>> find_customers_without_sales()
    ['江口堂']
    """
    result = sales().match(customers(), key="顧客ID", other_key="ID")
    return result.only_other.column("顧客名")


def match_by_two_keys() -> list[int]:
    """支店と商品の 2 つのキーで突き合わせる。

    >>> match_by_two_keys()
    [10]
    """
    targets = Table(["支店", "商品", "目標"], [{"支店": "大阪", "商品": "みかん", "目標": 10}])
    return sales().match(targets, key=["支店", "商品"]).matched.column("目標")


def match_ids_with_different_width() -> int:
    """0 埋めの有無が違う番号どうしを突き合わせる。

    >>> match_ids_with_different_width()
    4
    """
    padded = customers().map_column("ID", lambda value: zero_pad(value, 10))
    table = sales().map_column("顧客ID", lambda value: zero_pad(value, 10))
    return len(table.match(padded, key="顧客ID", other_key="ID").matched)


def find_changes_since_yesterday() -> list[dict]:
    """昨日の表と比べて、変わったセルを調べる。

    >>> find_changes_since_yesterday()
    [{'ID': '1002', '列': '地区', '変更前': '西', '変更後': '東'}]
    """
    yesterday = customers()
    rows = [{**row, "地区": "東"} if row["ID"] == 1002 else row for row in yesterday]
    return yesterday.diff(Table(yesterday.columns, rows), key="ID").changed.to_rows()


def transfer_values() -> list[int | str]:
    """キーが同じ行に、別の表の値を転記する。

    >>> transfer_values()
    [120, '']
    """
    stock = Table(["品番", "在庫"], [{"品番": "P1", "在庫": 100}, {"品番": "P2", "在庫": ""}])
    counted = Table(["コード", "数"], [{"コード": "P1", "数": 120}])
    result = stock.transfer_from(
        counted, mapping={"数": "在庫"}, read_key="コード", write_key="品番"
    )
    return result.table.column("在庫")


def update_or_append() -> list[dict]:
    """キーがあれば更新し、無ければ行を足す。

    >>> update_or_append()
    [{'品番': 'P1', '在庫': 120}, {'品番': 'P3', '在庫': 30}]
    """
    stock = Table(["品番", "在庫"], [{"品番": "P1", "在庫": 100}])
    arrived = Table(["品番", "在庫"], [{"品番": "P1", "在庫": 120}, {"品番": "P3", "在庫": 30}])
    result = stock.transfer_from(
        arrived, mapping={"在庫": "在庫"}, read_key="品番", write_key="品番"
    )
    return result.table.concat(result.only_in_read).to_rows()
