"""
サンプル: CSV を読んで Excel レポートを作る

comken の最初の一歩としてまず動かすサンプル。
CSV の読み込み（CSV）・絞り込みと集計（pandas）と、
Excel レポートの作成・見た目調整（Excel + Sheet）を通しで行う。

実行方法:
    リポジトリのルートで python -m examples.advanced.csv_to_excel_report.run

- 入力: このフォルダの data/売上明細.csv（同梱。外部システム・ネット接続は不要）
- 出力: このフォルダの output/売上レポート_YYYYMMDD.xlsx
"""

import logging
from pathlib import Path

from comken.core.dates import today
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Color, Excel

# 入出力はこのフォルダ内で完結させる（サンプル用。実プロジェクトではパスは config.ini に書く）
HERE = Path(__file__).parent
INPUT_CSV = HERE / "data" / "売上明細.csv"
OUTPUT_FOLDER = HERE / "output"

SHEET = "Sheet1"
HEADER_ROW = 1
TARGET_STAFF = "山田"
AMOUNT_COL = "金額"
AMOUNT_FORMAT = "#,##0"  # 3桁区切り表示

logger = logging.getLogger(__name__)


def main() -> None:
    with CSV(INPUT_CSV) as csv_file:
        sales = csv_file.read()
    # 金額のように数字だけの列は、pandas が数値として読む
    logger.info("CSV 読み込み: %d 件", len(sales))

    # 条件に一致する行だけ絞り込む
    target_rows = sales[sales["担当者"] == TARGET_STAFF]
    logger.info("%s の担当分: %d 件", TARGET_STAFF, len(target_rows))

    total = int(sales[AMOUNT_COL].sum())
    logger.info("全体の合計金額: %s 円", f"{total:,}")

    # 「売上レポート_20260713.xlsx」のような日付付きファイル名を組み立てる
    output_path = OUTPUT_FOLDER / f"売上レポート_{today():%Y%m%d}.xlsx"

    with Excel(output_path) as excel:
        sheet = excel.sheet(SHEET)
        headers = [str(column) for column in sales.columns]
        values = [headers, *sales.astype(object).values.tolist()]
        values.append(["合計", *([""] * (len(headers) - 2)), total])
        sheet.write_range(f"A1:E{len(values)}", values)

        # 見た目の調整（ヘッダー色付け・合計行の強調・列幅・ヘッダー固定）
        for col in range(1, len(headers) + 1):
            sheet.set_background(f"{chr(64 + col)}{HEADER_ROW}", Color.LIGHT_BLUE)
        last_row = len(values)
        sheet.format(f"A{last_row}", bold=True)
        sheet.format(f"E{last_row}", bold=True, number_format=AMOUNT_FORMAT)
        sheet.freeze_panes("A2")

    logger.info("レポート出力: %s", output_path)


if __name__ == "__main__":
    # ログの設定は、実プロジェクトでは setup_logging() / setup_local_logging()
    # が行う。このサンプルでは設定しない
    main()
