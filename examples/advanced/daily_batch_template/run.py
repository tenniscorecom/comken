"""
雛形: 日次バッチ（当日ファイルの取得 → Excel レポート）

新しい自動化ツールを作るときは、このフォルダをコピーして始めると速い。
「入力ファイルを探す → 加工する → 出力する」という
実務でいちばん多い形に、ログとエラー処理の書き方をひととおり含めてある。

事前準備:
    このフォルダの config.ini.example をコピーして config.ini を作り、
    フォルダパス等を環境に合わせて書き換える。

実行方法:
    リポジトリのルートで python -m examples.advanced.daily_batch_template.run
    （実プロジェクトに移すときは main.py にリネームし、
     templates/新規プロジェクト/実行.bat を組み合わせる）
"""

import logging

from comken.core.dates import today
from comken.core.files import find_dated_file
from comken.exceptions import ComkenError
from comken.run import backoffice  # イントラネットのツールなら intranet に変える
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel

from .config import config

SHEET = "Sheet1"
BATCH_NAME = "日次売上レポート"
# 探すファイル名。拡張子まで含めて書く
INPUT_NAME = "売上.csv"

logger = logging.getLogger(__name__)


def main() -> None:
    # 入力フォルダから「今日の日付が名前に入ったファイル」を探す。
    # 本日のファイルが無いときスキップ運用したいので ``FileNotFoundError``
    # （``ComkenFileNotFoundError`` の親）を捕まえて早期 return する
    try:
        source = find_dated_file(config.FILES.INPUT_FOLDER, INPUT_NAME)
    except FileNotFoundError:
        logger.info("本日分の入力ファイルがないため何もしません")
        return

    with CSV(source) as csv_file:
        table = csv_file.read()
    logger.info("読み込み: %s（%d 件）", source.name, len(table))

    # ↓↓↓ ここに実際の加工処理を書く（絞り込み・突合・集計など） ↓↓↓

    # ↑↑↑ ここまで ↑↑↑

    output_path = config.FILES.OUTPUT_FOLDER / f"{today():%Y%m%d}_{BATCH_NAME}.xlsx"
    with Excel(output_path) as excel:
        excel.create_data_sheet("PY_売上").create_table("PY_T_売上", table)
    logger.info("出力: %s", output_path)
    logger.info("%s 完了（%d 件）", BATCH_NAME, len(table))


if __name__ == "__main__":
    # ログの設定は、実プロジェクトでは setup_logging() / setup_local_logging()
    # が行う。このサンプルでは設定しない
    # 動きを確認したいだけのとき:
    #   from comken import dry_run; with dry_run(): backoffice(main, BATCH_NAME)
    # （ファイル出力をスキップして、流れだけ [DRY-RUN] ログで確認できる）
    try:
        # main を直接呼ばず社内 RPA 基盤に渡す。基盤が設定の初期化と時間計測をしてから呼ぶ
        backoffice(main, BATCH_NAME)
    except ComkenError as e:
        # comken のエラーはメッセージに対処法が入っている → ログを調査の起点にする
        logger.error("処理を中断しました: %s", e)
        raise
    except Exception:
        logger.exception("予期しないエラーが発生しました")
        raise
