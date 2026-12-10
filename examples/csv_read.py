"""
サンプル: CSV を DataFrame で読み、絞り込み・検索・集計する

読み取りは comken の CSV、絞り込みや集計は pandas の書き方そのままで行う。

実行方法:
    リポジトリのルートで python -m examples.csv_read
"""

import logging
from pathlib import Path

from comken.core.logger import setup_local_logging
from comken.toolbox.csv import CSV

HERE = Path(__file__).parent
CSV_PATH = HERE / "output" / "受注明細.csv"

logger = logging.getLogger(__name__)


def main() -> None:
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    CSV_PATH.write_text(
        "注文番号,得意先,担当者,金額\n"
        "A001,株式会社アルファ,山田,12000\n"
        "A002,株式会社ベータ,佐藤,8500\n"
        "A003,株式会社ガンマ,山田,4300\n",
        encoding="utf-8",
    )
    # 文字コードの判定・見出しの検査は comken が行う。金額は数値として読まれる
    with CSV(CSV_PATH, read_only=True) as csv_file:
        orders = csv_file.read()
    logger.info("全行: %d 件（先頭: %s）", len(orders), orders.iloc[0].to_dict())

    # 注文番号で 1 行を引く
    found = orders.set_index("注文番号").loc["A002"]
    logger.info("A002 の担当者: %s", found["担当者"])

    # 条件で絞り込む
    yamada = orders[orders["担当者"] == "山田"]
    logger.info("山田の受注: %d 件", len(yamada))

    # 担当者ごとに合計する
    totals = orders.groupby("担当者")["金額"].sum()
    logger.info("担当者別の合計: %s", totals.to_dict())


if __name__ == "__main__":
    setup_local_logging()
    main()
