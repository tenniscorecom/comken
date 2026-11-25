"""
src/run.py — 処理の本体

main.py から呼ばれる。ここに「実際にやりたいこと」を書く。
下は「CSV を読んで Excel レポートを作る」最小例。不要なら丸ごと書き換えてよい。
"""

import logging

from comken import config

logger = logging.getLogger(__name__)

# Python が書き換えるデータシートとテーブルの名前。接頭辞は自分で付ける
# （comken は接頭辞の有無を確かめて、無ければ止まる）
SHEET = "PY_レポート"
TABLE = "PY_T_レポート"


def run() -> None:
    """処理の入口。main.py から呼ばれる。"""
    # config.SECTION.KEY で config.ini（プロジェクト直下）の値を読む。
    # config.FILES. まで打つと Pylance で補完が出る（typings スタブは自動生成）。
    # 値をローカル変数に詰め替えず、使う場所で config.FILES.OUTPUT_FOLDER のまま書く。

    # ── ここに処理を書く ──────────────────────────────────────────────
    # 例:
    #   from comken.core.files import find_dated_file
    #   from comken.core.dates import today
    #   from comken.toolbox.csv import CSV
    #   from comken.toolbox.excel import Excel
    #
    #   with CSV(config.FILES.INPUT_CSV, read_only=True) as csv_file:
    #       table = csv_file.read()
    #   out = config.FILES.OUTPUT_FOLDER / f"レポート_{today():%Y%m%d}.xlsx"
    #   with Excel(out) as excel:
    #       excel.write(SHEET, TABLE, table)
    #   logger.info("出力しました: %s", out)
    # ──────────────────────────────────────────────────────────────────
    logger.info("run() を実装してください（出力先: %s）", config.FILES.OUTPUT_FOLDER)
