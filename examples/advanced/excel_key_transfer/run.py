"""
サンプル: CSV を参照して Excel に転記する（XLOOKUP / SUMIF 的転記）

「CSV の値を、注文ごとの一覧に流し込む」という定番処理を pandas で書く。
**キーが1件に決まるか、複数行あるか**で書き方が変わる。そこがこのサンプルの主題。

    注文マスタ（注文番号 → 顧客名）  1対1   merge()            → XLOOKUP に相当
    注文明細（注文番号 → 明細が複数） 1対多   groupby().sum()   → SUMIF に相当

実行方法:
    リポジトリのルートで python -m examples.advanced.excel_key_transfer.run

実行の流れ（外部システム・ネット接続は不要）:
    1. サンプルデータを output/ に生成する（注文マスタ.csv・注文明細.csv）
    2. 明細を注文番号ごとに合計する
    3. マスタに合計を merge() でつなぎ、請求一覧.xlsx に書き出す
"""

import logging
from pathlib import Path

import pandas as pd

from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel

HERE = Path(__file__).parent
OUTPUT_FOLDER = HERE / "output"
MASTER_CSV = OUTPUT_FOLDER / "注文マスタ.csv"
DETAIL_CSV = OUTPUT_FOLDER / "注文明細.csv"
INVOICE_XLSX = OUTPUT_FOLDER / "請求一覧.xlsx"

SHEET = "Sheet1"
KEY = "注文番号"
AMOUNT_COL = "C"
AMOUNT = "金額"
TOTAL = "合計金額"
AMOUNT_FORMAT = "#,##0"

# 注文ごとに1行のマスタ（実務では基幹システムから出力した CSV にあたる）
MASTER_ROWS = [
    {"注文番号": "A001", "顧客名": "株式会社アルファ"},
    {"注文番号": "A002", "顧客名": "ベータ商事"},
    {"注文番号": "A003", "顧客名": "ガンマ工業"},
]

# 1つの注文に複数行ぶら下がる明細。A001 は3行あるので、そのまま merge すると行が増える
DETAIL_ROWS = [
    {"注文番号": "A001", "商品": "ラケット", "金額": 48000},
    {"注文番号": "A001", "商品": "ガット", "金額": 12000},
    {"注文番号": "A001", "商品": "グリップ", "金額": 1500},
    {"注文番号": "A002", "商品": "シューズ", "金額": 18000},
    {"注文番号": "A003", "商品": "ボール", "金額": 4500},
]

logger = logging.getLogger(__name__)


def create_sample_files() -> None:
    """入力になる CSV を生成する（サンプルを自己完結させるための準備処理）。"""
    with CSV(MASTER_CSV) as csv_file:
        csv_file.replace(pd.DataFrame(MASTER_ROWS))
    with CSV(DETAIL_CSV) as csv_file:
        csv_file.replace(pd.DataFrame(DETAIL_ROWS))


def main() -> None:
    create_sample_files()

    with CSV(MASTER_CSV, read_only=True) as csv_file:
        master = csv_file.read()
    with CSV(DETAIL_CSV, read_only=True) as csv_file:
        details = csv_file.read()

    # ── 1対多の明細: 注文番号ごとに合計してから 1 行にする（SUMIF） ──────
    totals = details.groupby(KEY, as_index=False).agg(**{TOTAL: (AMOUNT, "sum")})
    logger.info("明細の合計: %s", totals.to_dict("records"))

    # ── 1対1 のマスタにつなぐ（XLOOKUP）。validate で「合計側は 1 キー 1 行」を確かめる ──
    invoices = master.merge(totals, on=KEY, how="left", validate="one_to_one")

    with Excel(INVOICE_XLSX) as excel:
        sheet = excel.sheet(SHEET)
        values = [list(invoices.columns), *invoices.astype(object).values.tolist()]
        sheet.write_range(f"A1:C{len(values)}", values)
        for row in range(2, len(values) + 1):
            sheet.format(f"{AMOUNT_COL}{row}", number_format=AMOUNT_FORMAT)

    logger.info("%d 件転記した: %s", len(invoices), INVOICE_XLSX)


if __name__ == "__main__":
    # ログの設定は、実プロジェクトでは setup_logging() / setup_local_logging()
    # が行う。このサンプルでは設定しない
    main()
