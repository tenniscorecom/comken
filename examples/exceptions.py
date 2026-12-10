"""サンプル: comken の例外を粒度に応じて捕まえる。"""

import logging
from pathlib import Path

from comken.core.logger import setup_local_logging
from comken.exceptions import ComkenError, CSVError
from comken.toolbox.csv import CSV

HERE = Path(__file__).parent
CSV_PATH = HERE / "output" / "例外確認.csv"

logger = logging.getLogger(__name__)


def main() -> None:
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    # 見出しが重複している CSV は、読む時点で comken が止める
    CSV_PATH.write_text("注文番号,注文番号\nA001,A002\n", encoding="utf-8")

    try:
        with CSV(CSV_PATH, read_only=True) as csv_file:
            csv_file.read()
    except CSVError as error:
        # この失敗だけ処理を分けたい場合は、個別例外を捕まえる。
        logger.error("個別に捕捉: %s", error)

    # 1 行目が空の CSV は列を決められない
    empty_csv_path = CSV_PATH.with_name("見出しなし.csv")
    empty_csv_path.write_text("\n", encoding="utf-8")
    try:
        with CSV(empty_csv_path, read_only=True) as csv_file:
            csv_file.read()
    except ComkenError as error:
        # 機能を問わず処理末尾でまとめるなら ComkenError を使う。
        logger.error("comken 全体で捕捉: %s", error)

    # メッセージ自体に対処法があり、例外名から ERRORS.md でも詳しく引ける。
    logger.info("運用時は表示された例外名を ERRORS.md で検索してください")


if __name__ == "__main__":
    setup_local_logging()
    main()
