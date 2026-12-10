"""サンプル: 列マッピングをコードの定数で渡す。

CSV の列名を Excel 側の列名に付け替えて書き出す。付け替えは pandas の ``rename`` で行う。
"""

import logging
from pathlib import Path

import pandas as pd

from comken.core.logger import setup_local_logging
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel

HERE = Path(__file__).parent
OUTPUT_FOLDER = HERE / "output"
SOURCE_CSV = OUTPUT_FOLDER / "受注.csv"
OUTPUT_PATH = OUTPUT_FOLDER / "請求一覧.xlsx"

# 転記する列の対応（転記元の見出し → 転記先の見出し）。
TRANSFER_MAPPING = {"取引先": "顧客名", "金額": "請求額"}

logger = logging.getLogger(__name__)


def main() -> None:
    OUTPUT_FOLDER.mkdir(parents=True, exist_ok=True)
    with CSV(SOURCE_CSV) as source_csv:
        source_csv.replace(
            pd.DataFrame([{"注文番号": "A001", "取引先": "株式会社アルファ", "金額": 12000}])
        )
    with CSV(SOURCE_CSV, read_only=True) as source_csv:
        source = source_csv.read()

    invoices = source[["注文番号", *TRANSFER_MAPPING]].rename(columns=TRANSFER_MAPPING)
    with Excel(OUTPUT_PATH) as destination:
        destination.create_sheet("PY_請求一覧").create_table("PY_T_請求一覧", invoices)

    logger.info("列の対応: %s（左: 転記元 → 右: 転記先）", TRANSFER_MAPPING)
    logger.info("Excel 転記: %s（%d 件）", OUTPUT_PATH, len(invoices))


if __name__ == "__main__":
    setup_local_logging()
    main()
