"""comken/core/dates/holidays.py — 祝日・会社休日と営業日の判定。

comken/core/dates/data/company_calendar.csv（国民の祝日＋会社休日を1つに
合成したもの）を読むだけで判定する。内閣府 CSV の読み取りと会社休日の
ルールは生成ツール（comken/core/dates/build.py、CLI は
python -m comken holidays）だけが持ち、このモジュールは知らない。
"""

from __future__ import annotations

import csv
import datetime as _dt
import logging
from pathlib import Path
from typing import Final

from comken.core.dates.clock import month_end, month_start, to_date, today
from comken.exceptions import HolidayError, WorkdayNotFoundError

logger = logging.getLogger(__name__)

# 1ヶ月未満で切れる場合に警告する日数。30 日 ≒ 「切れた瞬間まで気付かない」を避ける閾値
EXPIRING_WARNING_DAYS = 30

# 「次の営業日」を探すときの日数上限。祝日データが壊れていたり、社内管理表に
# 会社休日が広範囲に登録されていたりすると無限ループになるため、必ず上限を切る。
WORKDAY_SEARCH_LIMIT = 30


# 生成された「会社用カレンダー CSV」のパス。git 管理下の正本。
# Python 実行時と VBA 側の両方が同じファイルを読む
# （comken は共有サーバーへ直接参照で配布されるため）。
HOLIDAYS_CSV_PATH: Final[Path] = Path(__file__).parent / "data" / "company_calendar.csv"

# 既定カレンダーは初回に ``HOLIDAYS_CSV_PATH`` から遅延生成してプロセス内で使い回す。
_singleton: _Holidays | None = None


def _resolve_singleton() -> _Holidays:
    """プロセスで遅延生成された ``_Holidays`` を返す。"""
    global _singleton
    if _singleton is None:
        _singleton = _Holidays.load(HOLIDAYS_CSV_PATH)
    return _singleton


# ── 公開関数 ────────────────────────────────────────────────────────────


def warn_if_holidays_expiring_soon() -> None:
    """既定の会社用カレンダーの収録期限が近ければ、起動時に警告する。

    「収録最終日」（=``company_calendar.csv`` の最後の行）が今日から
    ``EXPIRING_WARNING_DAYS`` 未満で WARNING ログを 1 度だけ出す。
    同じ日に複数回呼んでも警告は 1 日 1 回だけ（``_maybe_warn_expiring``
    の重複防止をそのまま使う）。年 1 回の内閣府 CSV 更新が必要な時期を
    検知するのが目的。
    """
    cal = _resolve_singleton()
    cal._maybe_warn_expiring(today())


def is_holiday(target: _dt.date) -> bool:
    """``target`` が国民の祝日または会社休日に当たれば ``True``。

    ``company_calendar.csv`` の収録範囲（内閣府 CSV の最初の年〜最後の年）
    外の日付は国民の祝日も会社休日も付かない（常に ``False``）。範囲を延ばす
    には内閣府 CSV を入れ替えて ``python -m comken holidays`` で
    再生成する。
    """
    return _resolve_singleton().is_holiday(to_date(target))


def holiday_name(target: _dt.date) -> str | None:
    """``target`` の祝日・会社休日名称を返す。祝日でも会社休日でもなければ
    ``None``。
    """
    return _resolve_singleton().holiday_name(to_date(target))


def is_workday(
    target: _dt.date,
    *,
    skip_weekends: bool = True,
) -> bool:
    """``target`` が営業日なら ``True``。

    ``company_calendar.csv`` の判定で国民の祝日＋会社休日に当たれば休業。
    ``skip_weekends=True``（既定）なら土曜・日曜も休業扱いにする。
    ``False`` を渡すと、土曜・日曜であっても祝日でなければ「営業日」と
    判定される（振替休日を平日扱いするシナリオ向け）。

    「収録済み最終日 <= target」のときは期限切れを WARNING ログで 1度だけ
    通知する。判定自体は通常どおり行う（誤って平日扱いにならないよう、
    **収録範囲外は祝日ではない側に倒す**）。
    """
    target = to_date(target)
    cal = _resolve_singleton()
    cal._maybe_warn_expiring(target)
    # 土日を休業扱いにしてから、祝日・会社休日の判定へ進む。
    if skip_weekends and target.weekday() >= 5:  # 5 = Saturday, 6 = Sunday
        return False
    return not cal.is_holiday(target)


def workday(
    target: _dt.date,
    n: int,
    *,
    skip_weekends: bool = True,
) -> _dt.date:
    """``target`` から ``n`` 営業日後の日付を返す（Excel の ``WORKDAY(d, n)`` 互換）。

    ``n == 0`` のときは ``target`` を**そのまま**返す（``target`` が営業日か
    どうかを問わない）。``n`` が負なら前方向に進む。

    例: 2024/5/2（木、祝日前日）に ``workday(d, 1)`` を呼ぶと
    2024/5/7（火、5/3〜5/6 が祝日＋土日）を返す。

    Raises:
        WorkdayNotFoundError: 探索が ``WORKDAY_SEARCH_LIMIT`` に達した。
    """
    target = to_date(target)
    if n == 0:
        return target
    # 1 営業日ずつ n 回ずらす。n が負なら後ろ方向へ進む。
    cursor = target
    steps = abs(n)
    step_days = 1 if n > 0 else -1
    for _ in range(steps):
        cursor = _step_workday(cursor, step_days, skip_weekends=skip_weekends)
    return cursor


def count_workdays(
    start: _dt.date,
    end: _dt.date,
    *,
    skip_weekends: bool = True,
) -> int:
    """``start`` から ``end`` までの**両端を含む**営業日数を返す
    （Excel の ``NETWORKDAYS(start, end)`` 互換）。

    ``start <= end`` のときは正の数を、``start > end`` のときは負の数を返す
    （``end`` から ``start`` までの営業日数に -1 を掛けた値）。
    ``start == end`` のとき、その日が営業日なら ``1``、休みなら ``0``。

    営業日判定は ``is_workday`` と同じ（``skip_weekends`` の意味も同じ）。
    ``WORKDAY_SEARCH_LIMIT`` は使わない（日数を数えるだけなので、
    祝日データが壊れていても上限に当たって例外にはならない）。
    """
    start, end = to_date(start), to_date(end)
    # 開始日と終了日を入れ替えても数え方は同じなので、小さいほうを先に
    # 走査し、向きは符号で表す。
    if start <= end:
        lo, hi = start, end
        sign = 1
    else:
        lo, hi = end, start
        sign = -1
    cursor = lo
    count = 0
    one_day = _dt.timedelta(days=1)
    while cursor <= hi:
        if is_workday(cursor, skip_weekends=skip_weekends):
            count += 1
        cursor += one_day
    return sign * count


def _step_workday(
    target: _dt.date,
    step_days: int,
    *,
    skip_weekends: bool,
) -> _dt.date:
    """``target`` から ``step_days`` 日方向へ 1 営業日分進める。"""
    return _search_workday(
        start=target + _dt.timedelta(days=step_days),
        step_days=step_days,
        skip_weekends=skip_weekends,
    )


def non_workdays_after(
    target: _dt.date,
    *,
    skip_weekends: bool = True,
) -> list[_dt.date]:
    """``target`` の翌日から、次の営業日の前日までの休みの日（連休）を日付順に返す。

    ``target`` の翌日が営業日なら空リスト。``target`` 自身は含まない。
    ``WORKDAY_SEARCH_LIMIT`` 日分で打ち切る（``workday`` と違い、
    営業日が見つからなくても例外にしない。祝日データが壊れているときの無限ループ防止）。
    """
    return _non_workday_run(to_date(target), step_days=1, skip_weekends=skip_weekends)


def non_workdays_before(
    target: _dt.date,
    *,
    skip_weekends: bool = True,
) -> list[_dt.date]:
    """``target`` の前日から、前の営業日の翌日までの休みの日（連休）を返す。

    ``target`` に近い順に並ぶ。``target`` の前日が営業日なら空リスト。
    ``target`` 自身は含まない。打ち切りは ``non_workdays_after`` と同じ。
    """
    return _non_workday_run(to_date(target), step_days=-1, skip_weekends=skip_weekends)


def workday_on_or_after(
    target: _dt.date,
    *,
    skip_weekends: bool = True,
) -> _dt.date:
    """``target`` 以降で最初の営業日（``target`` を含む）。

    ``target`` が営業日なら ``target`` をそのまま返す。
    営業日でなければ、``workday(target, 1)`` と同じ動きで翌日以降を探す。

    Raises:
        WorkdayNotFoundError: ``WORKDAY_SEARCH_LIMIT`` 日探索しても
            営業日が見つからなかった。
    """
    target = to_date(target)
    if is_workday(target, skip_weekends=skip_weekends):
        return target
    return _step_workday(target, 1, skip_weekends=skip_weekends)


def workday_on_or_before(
    target: _dt.date,
    *,
    skip_weekends: bool = True,
) -> _dt.date:
    """``target`` 以前で最初の営業日（``target`` を含む）。

    ``target`` が営業日なら ``target`` をそのまま返す。
    営業日でなければ、``workday(target, -1)`` と同じ動きで前日以前を探す。

    Raises:
        WorkdayNotFoundError: ``WORKDAY_SEARCH_LIMIT`` 日探索しても
            営業日が見つからなかった。
    """
    target = to_date(target)
    if is_workday(target, skip_weekends=skip_weekends):
        return target
    return _step_workday(target, -1, skip_weekends=skip_weekends)


def first_workday(
    target: _dt.date,
    *,
    skip_weekends: bool = True,
) -> _dt.date:
    """``target`` が属する月の最初の営業日。

    Raises:
        WorkdayNotFoundError: その月に営業日が 1日も無いとき。
    """
    start = month_start(target)
    try:
        return workday_on_or_after(start, skip_weekends=skip_weekends)
    except WorkdayNotFoundError as error:
        raise WorkdayNotFoundError(
            f"{target.year} 年 {target.month} 月に営業日が見つかりません: {error}"
        ) from error


def last_workday(
    target: _dt.date,
    *,
    skip_weekends: bool = True,
) -> _dt.date:
    """``target`` が属する月の最後の営業日。

    月末が土日・祝日のときは直前の営業日に遡る（例: 8/31 が日曜なら 8/29 金）。

    Raises:
        WorkdayNotFoundError: その月に営業日が 1日も無いとき。
    """
    end = month_end(target)
    try:
        return workday_on_or_before(end, skip_weekends=skip_weekends)
    except WorkdayNotFoundError as error:
        raise WorkdayNotFoundError(
            f"{target.year} 年 {target.month} 月に営業日が見つかりません: {error}"
        ) from error


def nth_workday(
    target: _dt.date,
    n: int,
    *,
    skip_weekends: bool = True,
) -> _dt.date:
    """``target`` が属する月の第 ``n`` 営業日を返す（``n`` は 1 始まり）。

    月の初日から数えて ``n`` 番目の営業日。
    その月の営業日数を超える ``n`` を渡すと ``WorkdayNotFoundError``。
    負の ``n`` は受け付けない。

    Raises:
        WorkdayNotFoundError: ``n`` が 1 未満、またはその月の営業日数を超える。
    """
    if n < 1:
        raise WorkdayNotFoundError(f"第 n 営業日の n は 1 以上で指定してください（指定値: {n}）")
    start = month_start(target)
    end = month_end(target)
    # 月の初日から 1 つずつ営業日を拾う。n 個目が月の外に出たらエラー。
    cursor = start
    for _ in range(n):
        try:
            cursor = workday_on_or_after(cursor, skip_weekends=skip_weekends)
        except WorkdayNotFoundError as error:
            raise WorkdayNotFoundError(
                f"{target.year} 年 {target.month} 月に {n} 営業日は存在しません: {error}"
            ) from error
        if cursor > end:
            raise WorkdayNotFoundError(
                f"{target.year} 年 {target.month} 月に {n} 営業日は存在しません"
                f"（最終営業日: {end}）"
            )
        cursor = cursor + _dt.timedelta(days=1)
    # ループを抜けた時点で ``cursor`` は「n 番目の翌営業日」を指している。
    # ひとつ戻して返す。
    return cursor - _dt.timedelta(days=1)


# ── 内部実装 ────────────────────────────────────────────────────────────


class _Holidays:
    """``company_calendar.csv`` を読み込んで保持する祝日カレンダー本体。

    国民の祝日と会社休日を区別せず、``{日付: 名称}`` の単純な辞書に保持する
    （生成ツールが「国民の祝日が先勝ち」で1行に焼き込んでいるため、実行時に
    優先順位の判定は不要）。
    """

    def __init__(self, holidays: dict[_dt.date, str]) -> None:
        """``{日付: 祝日・会社休日名}`` の辞書を保持するカレンダーを作る。

        収録最終日と「警告を 1 度だけ出す」ための印もここで決める。
        """
        self._holidays = holidays
        # 収録最終日。``is_workday`` が呼ばれるたびに期限切れの確認（``_maybe_warn_expiring``）
        # が走るので、毎回 ``max()`` で全件をなめないよう、読み込み時に1度だけ求める
        self._last_known: _dt.date | None = max(holidays) if holidays else None
        # 期限切れ警告を「同じ日に 1度だけ」出すためのキャッシュキー
        self._expiry_warned_on: _dt.date | None = None
        # 収録範囲外の日付を問い合わせたときの警告を「プロセスで 1度だけ」出すためのフラグ
        self._out_of_range_warned: bool = False

    @classmethod
    def load(cls, path: str | Path) -> _Holidays:
        """``company_calendar.csv`` 形式のファイルを読み ``_Holidays`` を返す。

        列は ``date`` / ``name`` の 2 列のみ。文字コードは UTF-8 BOM 付き
        （Excel・VBA 双方で文字化けしないため）。ヘッダーが違ったり日付が
        解釈できない行があれば ``HolidayError`` を上げる。
        """
        file_path = Path(path)
        if not file_path.exists():
            raise _format_error(
                file_path,
                "ファイルが存在しません。"
                "python -m comken holidays を実行して"
                " company_calendar.csv を生成してください。",
            )
        # 文字コードは UTF-8 BOM 付き（書き出し側 fix）。CP932 で読もうとすると
        # 日本語が化けるので、明示的に utf-8-sig を渡す
        with file_path.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.reader(file)
            try:
                header = next(reader)
            except StopIteration:
                raise _format_error(
                    file_path, "ヘッダー行がありません（date, name が必要です）。"
                ) from None
            if [h.strip() for h in header] != ["date", "name"]:
                raise _format_error(
                    file_path,
                    f"ヘッダーが date, name ではありません: {header!r}",
                )
            holidays: dict[_dt.date, str] = {}
            # 1 行ずつ読んで {日付: 名称} の辞書にする。空行は読み飛ばし、
            # 列数が足りない行はエラーにする（黙って捨てると祝日が抜けた
            # 表になり、判定が静かに狂う）。
            for line_number, row in enumerate(reader, start=2):
                if not row or (len(row) == 1 and not row[0]):
                    continue
                if len(row) < 2:
                    raise _format_error(
                        file_path,
                        f"{line_number} 行目の列数が不足しています: {row!r}",
                    )
                date_text = row[0].strip()
                name = row[1].strip()
                if not name:
                    # 空の名前は「国民の祝日が先勝ちで選ばれた会社休日側」が
                    # 生成段階で消えているため、ここでは警告のみ
                    logger.warning("company_calendar.csv の空名称をスキップ: %s", date_text)
                    continue
                try:
                    parsed = _dt.datetime.strptime(  # noqa: DTZ007  # 業務日付として naive で扱う
                        date_text, "%Y-%m-%d"
                    ).date()
                except ValueError as error:
                    raise _format_error(
                        file_path,
                        f"{line_number} 行目の日付を解釈できません: {date_text!r}",
                    ) from error
                holidays[parsed] = name
        if not holidays:
            raise _format_error(
                file_path,
                "日付として解釈できる行が 1件もありませんでした。"
                "python -m comken holidays を再実行してください。",
            )
        return cls(holidays)

    def is_holiday(self, target: _dt.date) -> bool:
        """``target`` が ``company_calendar.csv`` に登録されていれば ``True``。"""
        return target in self._holidays

    def holiday_name(self, target: _dt.date) -> str | None:
        """``target`` の祝日・会社休日名称を返す。無ければ ``None``。"""
        return self._holidays.get(target)

    def last_known_date(self) -> _dt.date | None:
        """収録済みのうち最も新しい日付。無ければ ``None``。"""
        return self._last_known

    def days_until_expiry(self, today: _dt.date) -> int:
        """``today`` から収録最終日までの日数。最終日を過ぎていれば負の値。

        収録済み祝日が無いと ``-1``。
        """
        last = self.last_known_date()
        if last is None:
            return -1
        return (last - today).days

    def _maybe_warn_expiring(self, target: _dt.date) -> None:
        """期限切れが近いとき、または収録範囲外の日付を問い合わせたとき、
        **それぞれ 1度だけ** WARNING ログを出す。

        範囲外は問い合わせた日付 ``target`` で、期限切れは**本当の今日**で判定する。
        期限切れを ``target`` で判定すると、収録最終日に近い日付をいくつも問い合わせる
        処理（年末の営業日計算など）で日付の数だけ警告が出てしまう。

        - 範囲外警告はプロセスで 1度だけ（``_out_of_range_warned``）
        - 期限切れ警告は「同じ日付で 1度だけ」（``_expiry_warned_on``）
        - 収録データが空のときは両方とも出さない（既存挙動を維持）
        - 範囲外警告と期限切れ警告が両方該当するときは、範囲外側を先に出す
          （問い合わせた日付が既に最終日を過ぎている時点で期限も過ぎているため、
          先に問題の本質を読ませる）
        """
        last = self.last_known_date()
        if last is None:
            return
        if not self._out_of_range_warned and target > last:
            logger.warning(
                "会社用カレンダーの収録範囲外の日付が問い合わせられました: %s"
                "（最終収録日: %s）。"
                "この日以降は国民の祝日・会社休日が付きません。"
                "内閣府の syukujitsu.csv を更新して"
                "comken/core/dates/data/syukujitsu.csv を上書きし、"
                "python -m comken holidays を実行して"
                "comken/core/dates/data/company_calendar.csv を"
                "再生成してください（docs/機能/dates.md の「年1回の更新手順」参照）。",
                target,
                last,
            )
            self._out_of_range_warned = True
            return
        current = today()
        if self._expiry_warned_on == current:
            return
        remaining = self.days_until_expiry(current)
        if 0 <= remaining < EXPIRING_WARNING_DAYS:
            logger.warning(
                "会社用カレンダーの収録期限が近づいています: 残り %d 日"
                "（最終収録日: %s）。"
                "内閣府の syukujitsu.csv をダウンロードして"
                "comken/core/dates/data/syukujitsu.csv を上書きし、"
                "python -m comken holidays を実行して"
                "comken/core/dates/data/company_calendar.csv を更新し、"
                "コミット・タグ打ちして配布してください"
                "（docs/機能/dates.md の「年1回の更新手順」参照）。",
                remaining,
                last,
            )
            self._expiry_warned_on = current


def _non_workday_run(
    target: _dt.date,
    *,
    step_days: int,
    skip_weekends: bool,
) -> list[_dt.date]:
    """``target`` の隣から ``step_days`` 日ずつ進み、営業日に着くまでの休みの日を集める。"""
    run: list[_dt.date] = []
    # 隣から 1 日ずつ進み、営業日に当たるまで休みを集める。
    # 上限に達しても例外にはしない（``workday`` と違い、見つからなくても
    # 集まった分だけを返す）。
    cursor = target + _dt.timedelta(days=step_days)
    for _ in range(WORKDAY_SEARCH_LIMIT):
        if is_workday(cursor, skip_weekends=skip_weekends):
            break
        run.append(cursor)
        cursor += _dt.timedelta(days=step_days)
    return run


def _search_workday(
    *,
    start: _dt.date,
    step_days: int,
    skip_weekends: bool,
) -> _dt.date:
    """``start`` から ``step_days`` 日ずつ進め（または戻し）て最初の営業日を探す。

    ``WORKDAY_SEARCH_LIMIT`` を超えると ``WorkdayNotFoundError``
    を上げる（祝日データが壊れている／社内休日が広範囲なときの無限ループ防止）。
    """
    if step_days == 0:
        raise ValueError("step_days には 0 以外の値を渡してください")
    # 1 日ずつ進め（または戻して）最初の営業日を探す。上限までに
    # 見つからなければ ``WorkdayNotFoundError``。
    cursor = start
    for _ in range(WORKDAY_SEARCH_LIMIT):
        if is_workday(cursor, skip_weekends=skip_weekends):
            return cursor
        cursor += _dt.timedelta(days=step_days)
    raise WorkdayNotFoundError(
        f"{WORKDAY_SEARCH_LIMIT} 日探索しても営業日が見つかりません。"
        "祝日データに過不足がないか、社内休日が広範囲に登録されていないか確認してください。"
    )


# ── HolidayError の文言ヘルパー ─────────────────────────────────────────
# 呼び出し側が型で分ける必要が無い Holidays 由来エラーは、 ``HolidayError`` を
# 直接送出して具体的な状況をメッセージで伝える。


def _format_error(path: Path | str, detail: str) -> HolidayError:
    """会社用カレンダーCSV 以外を読んだときの ``HolidayError``。"""
    return HolidayError(f"会社用カレンダーCSV を読み取れませんでした: {path}\n{detail}")
