"""
サンプル: Excel のデータテーブルを DataFrame で読み取る

実行方法:
    リポジトリのルートで python -m examples.excel_read
"""

import logging
from pathlib import Path

import pandas as pd

from comken.core.logger import setup_local_logging
from comken.toolbox.excel import Excel

HERE = Path(__file__).parent
EXCEL_PATH = HERE / "output" / "在庫一覧.xlsx"
# Python が書き換えるシートとテーブルには、接頭辞を自分で付ける
SHEET_NAME = "PY_在庫"
TABLE_NAME = "PY_T_在庫"

logger = logging.getLogger(__name__)


def main() -> None:
    stock = pd.DataFrame(
        [
            {"商品コード": "P001", "商品名": "コピー用紙", "在庫数": 25},
            {"商品コード": "P002", "商品名": "ボールペン", "在庫数": 40},
        ]
    )
    with Excel(EXCEL_PATH) as excel:
        excel.write(SHEET_NAME, TABLE_NAME, stock)

    with Excel(EXCEL_PATH, read_only=True) as excel:
        frame = excel.read_table(TABLE_NAME)

    logger.info("先頭行: %s", frame.iloc[0].to_dict())
    logger.info("読み取り: %d 件", len(frame))


if __name__ == "__main__":
    setup_local_logging()
    main()
