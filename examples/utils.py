"""サンプル: 再試行・待機・文字列正規化・現在時刻。

表の差分は pandas の merge で取る（examples/advanced/csv_diff_report を参照）。
"""

import logging

from comken.core.dates import now
from comken.core.logger import setup_local_logging
from comken.core.retry import retry
from comken.core.text import normalize, remove_spaces
from comken.core.wait import wait_until

RETRY_COUNT = 2

logger = logging.getLogger(__name__)


def main() -> None:
    attempts = 0

    @retry(times=RETRY_COUNT, wait=0, on=(RuntimeError,))
    def unstable_operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < RETRY_COUNT:
            raise RuntimeError("一時的な失敗")
        return "成功"

    logger.info("retry: %s（%d 回目）", unstable_operation(), attempts)
    logger.info("wait_until: %s", wait_until(lambda: True, timeout=0))
    logger.info(
        "正規化: %s / 前後空白: %s / 全空白: %s",
        normalize("ＡＢＣ１２３"),
        "　山田　".strip(),
        remove_spaces("03 1234　5678"),
    )
    logger.info("now(): %s", now().isoformat())


if __name__ == "__main__":
    setup_local_logging()
    main()
