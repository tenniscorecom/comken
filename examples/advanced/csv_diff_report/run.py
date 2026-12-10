"""
サンプル: 昨日と今日の CSV を比較して差分レポート（Excel）を作る

「毎日更新されるデータの変更点だけ知りたい」という定番処理を動かす。
pandas の ``merge(indicator=True)`` で追加・削除・変更を検出し、区分ごとに色分けした
Excel レポートにまとめる。

実行方法:
    リポジトリのルートで python -m examples.advanced.csv_diff_report.run

実行の流れ（外部システム・ネット接続は不要）:
    1. サンプルデータを output/ に生成する（名簿_昨日.csv と 名簿_今日.csv）
    2. 社員番号をキーに突合し、追加・削除・変更を検出する
    3. 区分（追加=緑 / 削除=赤 / 変更=黄）で色分けした Excel レポートを出力する
"""

import logging
from pathlib import Path

import pandas as pd

from comken.core.dates import today
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Color, Excel

HERE = Path(__file__).parent
OUTPUT_FOLDER = HERE / "output"
YESTERDAY_CSV = OUTPUT_FOLDER / "名簿_昨日.csv"
TODAY_CSV = OUTPUT_FOLDER / "名簿_今日.csv"

SHEET = "Sheet1"
HEADER_ROW = 1
KEY = "社員番号"
VALUE_COLUMNS = ["氏名", "部署"]

STATUS_COL = "区分"
DETAIL_COL = "変更内容"
STATUS_ADDED = "追加"
STATUS_REMOVED = "削除"
STATUS_CHANGED = "変更"
REPORT_HEADERS = [STATUS_COL, KEY, *VALUE_COLUMNS, DETAIL_COL]
FILL_COLORS = {
    STATUS_ADDED: Color.LIGHT_GREEN,
    STATUS_REMOVED: Color.RED,
    STATUS_CHANGED: Color.YELLOW,
}

# サンプル用のデータ（今日は 002 の部署が変わり、003 が消え、004 が増えている）
YESTERDAY_ROWS = [
    {"社員番号": "001", "氏名": "山田 太郎", "部署": "営業部"},
    {"社員番号": "002", "氏名": "佐藤 花子", "部署": "総務部"},
    {"社員番号": "003", "氏名": "田中 一郎", "部署": "開発部"},
]
TODAY_ROWS = [
    {"社員番号": "001", "氏名": "山田 太郎", "部署": "営業部"},
    {"社員番号": "002", "氏名": "佐藤 花子", "部署": "経理部"},
    {"社員番号": "004", "氏名": "鈴木 次郎", "部署": "営業部"},
]

logger = logging.getLogger(__name__)


def create_sample_files() -> None:
    """入力になる CSV を生成する（サンプルを自己完結させるための準備処理）。"""
    with CSV(YESTERDAY_CSV) as csv_file:
        csv_file.replace(pd.DataFrame(YESTERDAY_ROWS))
    with CSV(TODAY_CSV) as csv_file:
        csv_file.replace(pd.DataFrame(TODAY_ROWS))


def change_detail(row: pd.Series) -> str:
    """変わった列だけを「部署: 総務部 → 経理部」の形にまとめる。"""
    parts = [
        f"{column}: {row[f'{column}_前']} → {row[f'{column}_後']}"
        for column in VALUE_COLUMNS
        if row[f"{column}_前"] != row[f"{column}_後"]
    ]
    return " / ".join(parts)


def build_report(before: pd.DataFrame, after: pd.DataFrame) -> pd.DataFrame:
    """2 つの表をキーで突合し、区分・行データ・変更内容のレポートにする。"""
    merged = before.merge(after, on=KEY, how="outer", suffixes=("_前", "_後"), indicator=True)

    removed = merged[merged["_merge"] == "left_only"]
    added = merged[merged["_merge"] == "right_only"]
    both = merged[merged["_merge"] == "both"]
    changed = both[both.apply(change_detail, axis=1) != ""]

    def rows(frame: pd.DataFrame, status: str, suffix: str) -> pd.DataFrame:
        report = frame[[KEY, *[f"{column}{suffix}" for column in VALUE_COLUMNS]]]
        report.columns = [KEY, *VALUE_COLUMNS]
        report.insert(0, STATUS_COL, status)
        report[DETAIL_COL] = ""
        return report

    changed_rows = rows(changed, STATUS_CHANGED, "_後")
    changed_rows[DETAIL_COL] = changed.apply(change_detail, axis=1).tolist()
    return pd.concat(
        [rows(added, STATUS_ADDED, "_後"), rows(removed, STATUS_REMOVED, "_前"), changed_rows],
        ignore_index=True,
    )


def main() -> None:
    create_sample_files()

    # 社員番号は先頭のゼロを残すため文字列で読む（数値にすると "001" が 1 になる）
    with CSV(YESTERDAY_CSV, read_only=True, dtype={KEY: str}) as csv_file:
        before = csv_file.read()
    with CSV(TODAY_CSV, read_only=True, dtype={KEY: str}) as csv_file:
        after = csv_file.read()

    report = build_report(before, after)
    counts = report[STATUS_COL].value_counts()
    logger.info(
        "追加 %d 件 / 削除 %d 件 / 変更 %d 件",
        counts.get(STATUS_ADDED, 0),
        counts.get(STATUS_REMOVED, 0),
        counts.get(STATUS_CHANGED, 0),
    )
    if report.empty:
        logger.info("差分がないためレポートは作りません")
        return

    output_path = OUTPUT_FOLDER / f"差分レポート_{today():%Y%m%d}.xlsx"
    with Excel(output_path) as excel:
        sheet = excel.sheet(SHEET)
        values = [REPORT_HEADERS, *report[REPORT_HEADERS].values.tolist()]
        sheet.write_range(f"A1:E{len(values)}", values)
        # 区分セルを色分けする（データはヘッダーの次の行から始まる）
        for i, status in enumerate(report[STATUS_COL], start=HEADER_ROW + 1):
            sheet.set_background(f"A{i}", FILL_COLORS[status])
        sheet.freeze_panes("A2")

    logger.info("差分レポート出力: %s", output_path)


if __name__ == "__main__":
    # ログの設定は、実プロジェクトでは setup_logging() / setup_local_logging()
    # が行う。このサンプルでは設定しない
    main()
