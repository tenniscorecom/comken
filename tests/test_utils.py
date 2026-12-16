"""
utils モジュールのテスト。

実行方法:
    リポジトリのルートで python -m pytest tests/ -v
"""

import datetime
import logging
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from comken import dry_run
from comken.core.dates import now, parse_cell_date, today
from comken.core.dates.parse import date_in_name, dates_in_name
from comken.core.files import (
    atomic_write,
    copy_file,
    delete_file,
    find_dated_file,
    local_copy,
    move_file,
)
from comken.core.files.ops import cleanup_stale_tmp, copy_to_local_if_large, project_dir
from comken.core.table import Table
from comken.core.table.diff import diff_row, index_by_key
from comken.core.text import (
    is_enabled_mark,
    is_true_word,
    normalize,
    remove_spaces,
)
from comken.core.wait import wait_until
from comken.exceptions import BrowserError, ColumnNotFoundError, FileSuffixMissingError
from comken.exceptions.tables import TableDuplicateKeyError
from comken.toolbox.browser.download import DownloadDir
from comken.toolbox.windows import Paths

_ROOT = Path(__file__).resolve().parent.parent


def _patch_replace_error(src: Path, winerror: int, message: str):
    """1回目の ``replace`` だけを指定の winerror で失敗させるパッチを返す。

    2回目以降（自分自身への replaceなど）は本物の動作に戻す。
    Windows の実機では、別のドライブへ ``os.replace`` すると winerror 17 になる。
    テストでは実際に別のドライブを持ってはいないため、このエラーを作って
    同じ動きを確認する。
    """

    real_replace = Path.replace
    state = {"count": 0}

    def fake_replace(self, other):
        state["count"] += 1
        if state["count"] == 1:
            raise OSError(18, message, str(self), winerror)
        return real_replace(self, other)

    return patch.object(type(src), "replace", fake_replace)


def _patch_cross_drive_move(src: Path):
    """別ドライブへの移動（winerror 17）を再現するパッチを返す。"""
    return _patch_replace_error(src, 17, "別のドライブへ移動できません")


class TestClock:
    def test_now_has_timezone(self):
        assert now().tzinfo is not None

    def test_today_returns_date(self):
        assert isinstance(today(), datetime.date)

    def test_now_returns_local_time_not_utc(self):
        """UTC ではなく PC のローカル時刻を返す。

        now() を UTC のままにすると、日本時間の 0:00〜9:00 の間は date() が前日になり、
        「今日のファイル」の判定や日付付きファイル名が1日ずれる。
        うっかり .astimezone() を削られたときに、この検証で気づけるようにしておく。
        """
        # OS が持つローカルのUTCオフセット（夏時間の有無も考慮する）
        is_dst = time.daylight and time.localtime().tm_isdst > 0
        expected_offset = datetime.timedelta(seconds=-(time.altzone if is_dst else time.timezone))

        assert now().utcoffset() == expected_offset

    def test_today_matches_the_date_on_the_pc_clock(self):
        """today() が PC の時計どおりの日付になる（1日ずれない）。"""
        year, month, day = time.localtime()[:3]

        assert today() == datetime.date(year, month, day)


class TestParseCellDate:
    """``comken.core.parse_cell_date`` の契約テスト。

    Excel のセル値は ``datetime.datetime`` / ``datetime.date`` / 文字列の
    どれでも来うる。 それぞれを ``date`` に揃え、読めなかった値は
    ``None`` を返す（例外にはしない）。
    """

    def test_returns_date_for_datetime_value(self) -> None:
        """Excel の日付型セル（``datetime.datetime``）を ``date`` にして返す。"""
        # Excel の日付セルはタイムゾーンを持たない。naive なまま渡すのが実際の入力
        cell_value = datetime.datetime(2026, 4, 22, 12, 30)  # noqa: DTZ001
        assert parse_cell_date(cell_value) == datetime.date(2026, 4, 22)

    def test_returns_same_date_for_date_value(self) -> None:
        """``date`` を渡したらそのまま返す。"""
        assert parse_cell_date(datetime.date(2026, 4, 22)) == datetime.date(2026, 4, 22)

    def test_returns_none_for_empty_cell(self) -> None:
        """空セル（``None``）と空白だけの文字列は ``None``。"""
        assert parse_cell_date(None) is None
        assert parse_cell_date("") is None
        assert parse_cell_date("   ") is None

    def test_returns_none_for_unreadable_text(self) -> None:
        """日付として読めない文字列は ``None``（例外にしない）。"""
        assert parse_cell_date("日付ではない") is None
        assert parse_cell_date("2026/13/45") is None

    def test_parses_each_supported_text_format(self) -> None:
        """受け付ける書式を全部試す。"""
        expected = datetime.date(2026, 4, 22)
        assert parse_cell_date("2026/04/22") == expected
        assert parse_cell_date("2026-04-22") == expected
        assert parse_cell_date("2026年04月22日") == expected
        assert parse_cell_date("2026/04/22 00:00:00") == expected
        assert parse_cell_date("2026-04-22T00:00:00") == expected
        assert parse_cell_date("2026-04-22 10:30:00") == expected
        assert parse_cell_date("2026/4/22 10:30") == expected  # Excel が CSV に書く形（秒なし）
        assert parse_cell_date("2026-04-22 10:30") == expected
        assert parse_cell_date("2026.04.22") == expected
        assert parse_cell_date("20260422") == expected

    def test_digits_must_be_exactly_eight(self) -> None:
        """strptime は 7 桁も通すので、8 桁ちょうどの文字列だけを日付にする。"""
        assert parse_cell_date("2026422") is None
        assert parse_cell_date("202604221") is None

    def test_strips_surrounding_whitespace(self) -> None:
        """文字列の前後の空白は落として解釈する。"""
        assert parse_cell_date(" 2026/04/22 ") == datetime.date(2026, 4, 22)

    def test_returns_none_for_non_date_objects(self) -> None:
        """``int`` / ``float`` を渡しても ``None``。"""
        assert parse_cell_date(20260422) is None
        assert parse_cell_date(2026.0) is None


def test_date_in_name_is_available_from_public_package() -> None:
    assert date_in_name("売上_20260729.csv") == datetime.date(2026, 7, 29)
    assert date_in_name("日付なし.csv") is None


def test_dates_in_name_returns_all_dates_in_order() -> None:
    """ファイル名に複数の日付があるとき、出現順にすべて返す。"""
    assert dates_in_name("一覧_20260801_20260831.xlsx") == [
        datetime.date(2026, 8, 1),
        datetime.date(2026, 8, 31),
    ]
    # 1 件のときは 1 要素のリスト
    assert dates_in_name("売上_20260729.csv") == [datetime.date(2026, 7, 29)]
    # 日付が無ければ空リスト
    assert dates_in_name("日付なし.csv") == []
    # 数字は揃っているが日付として成立しないものは結果に含まない
    assert dates_in_name("bad_20261345.xlsx") == []


def test_dates_in_name_reads_japanese_form() -> None:
    """「2026年12月05日」「2026年1月5日」も読み、ほかの形と混ざっても出現順に返す。"""
    assert date_in_name("請求_2026年12月05日.csv") == datetime.date(2026, 12, 5)
    assert date_in_name("請求_2026年1月5日.csv") == datetime.date(2026, 1, 5)
    assert dates_in_name("2026年1月5日〜20260131_集計.xlsx") == [
        datetime.date(2026, 1, 5),
        datetime.date(2026, 1, 31),
    ]
    assert dates_in_name("20260131_2026年1月5日.xlsx") == [
        datetime.date(2026, 1, 31),
        datetime.date(2026, 1, 5),
    ]
    # 前を数字で挟まれたものは日付にしない（番号の一部を拾わない）
    assert dates_in_name("No12026年1月5日.csv") == []


class TestFindDatedFile:
    """``find_dated_file()`` のテスト。

    「名前を含み、ファイル名の日付が対象日（``for_date`` / 今日）のファイル」
    を mtime 新しい順で 1 件返す。
    """

    def test_returns_today_file_with_yyyymmdd_at_end(self, tmp_path):
        """今日の日付のファイルが取れる（日付が末尾、書式 ``YYYYMMDD``）。"""
        today_text = today().strftime("%Y%m%d")
        (tmp_path / f"売上_{today_text}.xlsx").write_text("a", encoding="utf-8")
        (tmp_path / "売上_20260101.xlsx").write_text("b", encoding="utf-8")

        result = find_dated_file(tmp_path, "売上.xlsx")

        assert result.name == f"売上_{today_text}.xlsx"

    def test_returns_today_file_with_date_at_start(self, tmp_path):
        """日付が先頭にあっても取れる（書式 ``YYYY-MM-DD``）。"""
        today_text = today().strftime("%Y-%m-%d")
        (tmp_path / f"{today_text}_売上.xlsx").write_text("a", encoding="utf-8")
        (tmp_path / "2020-01-01_売上.xlsx").write_text("b", encoding="utf-8")

        result = find_dated_file(tmp_path, "売上.xlsx")

        assert result.name == f"{today_text}_売上.xlsx"

    def test_returns_today_file_with_date_in_middle(self, tmp_path):
        """日付が途中にあっても取れる（書式 ``YYYY_MM_DD``）。"""
        today_text = today().strftime("%Y_%m_%d")
        (tmp_path / f"売上_{today_text}_明細.xlsx").write_text("a", encoding="utf-8")
        (tmp_path / "売上_2020_01_01_明細.xlsx").write_text("b", encoding="utf-8")

        result = find_dated_file(tmp_path, "売上.xlsx")

        assert result.name == f"売上_{today_text}_明細.xlsx"

    def test_returns_today_file_with_dot_separator(self, tmp_path):
        """区切りがドットでも取れる。"""
        today_text = today().strftime("%Y.%m.%d")
        (tmp_path / f"売上{today_text}.xlsx").write_text("a", encoding="utf-8")
        (tmp_path / "売上2020.01.01.xlsx").write_text("b", encoding="utf-8")

        result = find_dated_file(tmp_path, "売上.xlsx")

        assert result.name == f"売上{today_text}.xlsx"

    def test_ignores_other_date(self, tmp_path):
        """別の日付のファイルは取れない。"""
        (tmp_path / "売上_20260101.xlsx").write_text("a", encoding="utf-8")
        (tmp_path / "売上_20200229.xlsx").write_text("b", encoding="utf-8")

        with pytest.raises(FileNotFoundError):
            find_dated_file(tmp_path, "売上.xlsx")

    def test_respects_for_date(self, tmp_path):
        """``for_date`` を指定するとその日のファイルが取れる。"""
        target = datetime.date(2026, 7, 29)
        (tmp_path / "売上_20260729.xlsx").write_text("a", encoding="utf-8")
        (tmp_path / "売上_20260730.xlsx").write_text("b", encoding="utf-8")

        result = find_dated_file(tmp_path, "売上.xlsx", for_date=target)

        assert result.name == "売上_20260729.xlsx"

    def test_returns_latest_mtime_when_multiple_match(self, tmp_path):
        """今日のファイルが複数あるとき mtime が新しい方が返る。"""
        today_text = today().strftime("%Y%m%d")
        older = tmp_path / f"売上_{today_text}_old.xlsx"
        newer = tmp_path / f"売上_{today_text}_new.xlsx"
        older.write_text("old", encoding="utf-8")
        newer.write_text("new", encoding="utf-8")
        # mtime を明示的に 10 秒ずらす（書込順では 1 秒未満の差に縮まる環境がある）
        older_ts = 1_700_000_000.0
        newer_ts = older_ts + 10.0
        os.utime(older, (older_ts, older_ts))
        os.utime(newer, (newer_ts, newer_ts))

        result = find_dated_file(tmp_path, "売上.xlsx")

        # 部分一致: stem に 売上 を含むファイルが対象。mtime 新しい方が返る
        assert result.name == f"売上_{today_text}_new.xlsx"

    def test_raises_file_not_found_when_no_match(self, tmp_path):
        """今日のファイルが無いときは ``ComkenFileNotFoundError``。
        ``FileNotFoundError`` でも捕まる。
        """
        from comken.exceptions import ComkenFileNotFoundError

        (tmp_path / "売上_20200101.xlsx").write_text("a", encoding="utf-8")

        # 2 つの経路でどちらも同じ例外を取れる
        # （ComkenFileNotFoundError は FileNotFoundError も継承）
        with pytest.raises(FileNotFoundError):
            find_dated_file(tmp_path, "売上.xlsx")
        with pytest.raises(ComkenFileNotFoundError):
            find_dated_file(tmp_path, "売上.xlsx")

    def test_other_extension_excluded(self, tmp_path):
        """拡張子が違うファイルは対象外。"""
        today_text = today().strftime("%Y%m%d")
        (tmp_path / f"売上_{today_text}.xlsx").write_text("a", encoding="utf-8")
        (tmp_path / f"売上_{today_text}.csv").write_text("b", encoding="utf-8")

        result = find_dated_file(tmp_path, "売上.csv")

        assert result.name == f"売上_{today_text}.csv"

    def test_missing_extension_raises(self, tmp_path):
        """拡張子なしの名前は ``FileSuffixMissingError``。"""
        with pytest.raises(FileSuffixMissingError):
            find_dated_file(tmp_path, "売上")

    def test_raises_when_folder_missing(self, tmp_path):
        """フォルダが無いときは ``ComkenFileNotFoundError``（``FileNotFoundError`` でもある）。"""
        from comken.exceptions import ComkenFileNotFoundError

        with pytest.raises(FileNotFoundError):
            find_dated_file(tmp_path / "no_such_folder", "売上.xlsx")
        with pytest.raises(ComkenFileNotFoundError):
            find_dated_file(tmp_path / "no_such_folder", "売上.xlsx")

    def test_raises_when_path_is_file(self, tmp_path):
        """パスがファイルのときは ``ComkenFileNotFoundError``。"""
        from comken.exceptions import ComkenFileNotFoundError

        file_path = tmp_path / "not_a_folder.txt"
        file_path.write_text("x", encoding="utf-8")
        with pytest.raises(ComkenFileNotFoundError):
            find_dated_file(file_path, "売上.xlsx")


class TestMoveFile:
    """move_file のテスト。"""

    def test_moves_into_existing_folder(self, tmp_path):
        """dst が既存フォルダなら、その中に同名で移動する。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        folder = tmp_path / "output"
        folder.mkdir()

        result = move_file(src, folder)

        assert result == folder / "report.xlsx"
        assert result.read_text(encoding="utf-8") == "data"
        assert not src.exists()

    def test_moves_to_file_path_with_auto_mkdir(self, tmp_path):
        """ファイルパス指定なら親フォルダを自動作成して移動する。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        target = tmp_path / "out" / "sub" / "売上.xlsx"

        result = move_file(src, target)

        assert result == target
        assert target.exists()

    def test_overwrites_existing_file(self, tmp_path):
        """移動先に同名ファイルがあれば上書きする。"""
        src = tmp_path / "report.xlsx"
        src.write_text("new", encoding="utf-8")
        target = tmp_path / "out" / "report.xlsx"
        target.parent.mkdir()
        target.write_text("old", encoding="utf-8")

        move_file(src, target)

        assert target.read_text(encoding="utf-8") == "new"

    def test_same_file_is_left_unchanged(self, tmp_path):
        """移動元と移動先が同じファイルなら、何もせずそのパスを返す。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")

        result = move_file(src, tmp_path)

        assert result == src
        assert src.read_text(encoding="utf-8") == "data"

    def test_copy_failure_preserves_source_and_existing_target(self, tmp_path):
        """ドライブ間コピーが失敗しても移動元と既存の移動先を残す。"""
        src = tmp_path / "report.xlsx"
        src.write_text("new", encoding="utf-8")
        target = tmp_path / "out" / "report.xlsx"
        target.parent.mkdir()
        target.write_text("old", encoding="utf-8")

        with (
            _patch_cross_drive_move(src),
            patch("comken.core.files.ops.shutil.copy2", side_effect=OSError("copy failed")),
            pytest.raises(OSError, match="copy failed"),
        ):
            move_file(src, target)

        assert src.read_text(encoding="utf-8") == "new"
        assert target.read_text(encoding="utf-8") == "old"
        assert list(target.parent.glob(f".{target.name}.*.tmp")) == []
        # 一時ファイルへ書いてから置き換えるので、残骸も残さない
        assert list(target.parent.glob("~report*.xlsx")) == []

    def test_raises_when_source_is_missing(self, tmp_path):
        """移動元が無いときは、移動先のフォルダを作らずに FileNotFoundError。"""
        src = tmp_path / "missing.xlsx"
        target = tmp_path / "out" / "report.xlsx"

        with pytest.raises(FileNotFoundError):
            move_file(src, target)

        assert not (tmp_path / "out").exists()

    def test_other_errors_are_not_treated_as_cross_drive(self, tmp_path):
        """winerror 17 以外の失敗は、コピーせずにそのまま上げる。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        target = tmp_path / "out" / "report.xlsx"

        with (
            _patch_replace_error(src, 13, "他のプロセスが使用中"),
            pytest.raises(OSError, match="他のプロセスが使用中"),
        ):
            move_file(src, target)

        assert src.exists()
        assert not target.exists()

    def test_copies_when_moving_across_drives(self, tmp_path):
        """別ドライブへの移動では、コピーしてから元を消す。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        target = tmp_path / "out" / "report.xlsx"

        with _patch_cross_drive_move(src):
            result = move_file(src, target)

        assert result == target
        assert target.read_text(encoding="utf-8") == "data"
        assert not src.exists()

    def test_cross_drive_move_deletes_read_only_source(self, tmp_path):
        """別ドライブへ移動するとき、読み取り専用の元も消せる。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        src.chmod(stat.S_IREAD)
        target = tmp_path / "out" / "report.xlsx"

        try:
            with _patch_cross_drive_move(src):
                result = move_file(src, target)
        finally:
            if src.exists():
                src.chmod(stat.S_IWRITE)

        assert result == target
        assert target.read_text(encoding="utf-8") == "data"
        assert not src.exists()

    def test_case_only_name_change_renames_the_file(self, tmp_path):
        """同じフォルダの中で大文字小文字だけが違う名前への変更なら、名前を変える。"""
        src = tmp_path / "Report.xlsx"
        src.write_text("data", encoding="utf-8")

        result = move_file(src, tmp_path / "report.xlsx")

        assert result == tmp_path / "report.xlsx"
        # Windows は大文字小文字を区別しないので、フォルダの中身を確かめる
        assert [p.name for p in tmp_path.iterdir()] == ["report.xlsx"]

    def test_target_without_extension_is_rejected(self, tmp_path):
        """移動先に拡張子が無く元にはあるとき、フォルダのつもりと見て止める。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        dst = tmp_path / "out"

        with pytest.raises(FileNotFoundError) as excinfo:
            move_file(src, dst)

        message = str(excinfo.value)
        assert str(dst) in message
        assert "フォルダ" in message
        assert "拡張子" in message
        assert not dst.exists()

    def test_dry_run_also_rejects_folder_like_target(self, tmp_path):
        """dry-run でも、フォルダのつもりの移動先は止める。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        dst = tmp_path / "out"

        with dry_run(), pytest.raises(FileNotFoundError):
            move_file(src, dst)

        assert not dst.exists()


class TestCopyFile:
    """copy_file のテスト。"""

    def test_read_only_source_can_be_copied_again(self, tmp_path):
        """読み取り専用の配布物を、毎日同じ場所へ配れる。"""
        src = tmp_path / "price.csv"
        src.write_text("1", encoding="utf-8")
        src.chmod(stat.S_IREAD)
        folder = tmp_path / "shared"
        folder.mkdir()

        copy_file(src, folder)
        copy_file(src, folder)

        assert (folder / "price.csv").read_text(encoding="utf-8") == "1"

    def test_copies_into_existing_folder(self, tmp_path):
        """dst が既存フォルダなら、その中に同名でコピーする（元は残る）。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        folder = tmp_path / "output"
        folder.mkdir()

        result = copy_file(src, folder)

        assert result == folder / "report.xlsx"
        assert src.exists()  # 元ファイルは残る

    def test_copies_to_file_path_with_auto_mkdir(self, tmp_path):
        """ファイルパス指定なら親フォルダを自動作成してコピーする。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        target = tmp_path / "out" / "backup.xlsx"

        result = copy_file(src, target)

        assert result == target
        assert target.read_text(encoding="utf-8") == "data"

    def test_same_file_is_left_unchanged(self, tmp_path):
        """コピー元とコピー先が同じファイルなら、何もせずそのパスを返す。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")

        result = copy_file(src, tmp_path)

        assert result == src
        assert src.read_text(encoding="utf-8") == "data"

    def test_raises_when_source_is_missing(self, tmp_path):
        """コピー元が無いときは、コピー先のフォルダを作らずに FileNotFoundError。"""
        src = tmp_path / "missing.xlsx"
        target = tmp_path / "out" / "report.xlsx"

        with pytest.raises(FileNotFoundError):
            copy_file(src, target)

        assert not (tmp_path / "out").exists()

    def test_copy_failure_keeps_the_previous_content(self, tmp_path):
        """コピーが途中で失敗しても、コピー先の前の内容が残る。"""
        src = tmp_path / "report.xlsx"
        src.write_text("new", encoding="utf-8")
        target = tmp_path / "out" / "report.xlsx"
        target.parent.mkdir()
        target.write_text("old", encoding="utf-8")

        def fake_copy2(_src_path, dst_path, **_kwargs):
            Path(dst_path).write_text("途中まで", encoding="utf-8")
            raise OSError("copy failed")

        with (
            patch("comken.core.files.ops.shutil.copy2", fake_copy2),
            pytest.raises(OSError, match="copy failed"),
        ):
            copy_file(src, target)

        assert target.read_text(encoding="utf-8") == "old"
        assert list(target.parent.glob("~report*.xlsx")) == []

    def test_target_without_extension_is_rejected(self, tmp_path):
        """コピー先に拡張子が無く元にはあるとき、フォルダのつもりと見て止める。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")
        dst = tmp_path / "backup"

        with pytest.raises(FileNotFoundError) as excinfo:
            copy_file(src, dst)

        message = str(excinfo.value)
        assert str(dst) in message
        assert "フォルダ" in message
        assert "拡張子" in message
        assert not dst.exists()


class TestCopyAndMoveInDryRun:
    def test_following_steps_run_to_the_end(self, tmp_path):
        """前の手順が作るはずのファイルが無くても、dry-run は最後まで流れる。"""
        src = tmp_path / "report.xlsx"
        src.write_text("data", encoding="utf-8")

        with dry_run():
            copied = copy_file(src, tmp_path / "work" / "report.xlsx")
            moved = move_file(copied, tmp_path / "sent" / "report.xlsx")
            result = copy_file(moved, tmp_path / "backup" / "report.xlsx")

        assert result == tmp_path / "backup" / "report.xlsx"
        assert list(tmp_path.iterdir()) == [src]


class TestDeleteFile:
    """delete_file のテスト。"""

    def test_deletes_existing_file(self, tmp_path):
        """存在するファイルを削除する。"""
        target = tmp_path / "report.xlsx"
        target.write_text("data", encoding="utf-8")

        delete_file(target)

        assert not target.exists()

    def test_raises_when_missing_and_missing_ok_is_false(self, tmp_path):
        """missing_ok=False で対象が無いと FileNotFoundError。"""
        missing = tmp_path / "ghost.xlsx"

        with pytest.raises(FileNotFoundError):
            delete_file(missing)

    def test_missing_ok_true_silently_succeeds(self, tmp_path):
        """missing_ok=True なら対象がなくても例外を出さない。"""
        missing = tmp_path / "ghost.xlsx"

        delete_file(missing, missing_ok=True)

        assert not missing.exists()

    def test_dry_run_skips_actual_delete(self, tmp_path):
        """dry-run では実ファイルを消さず、ログを出す。"""
        target = tmp_path / "report.xlsx"
        target.write_text("data", encoding="utf-8")

        with dry_run():
            delete_file(target)

        assert target.exists()  # dry-run では消えない
        assert target.read_text(encoding="utf-8") == "data"

    def test_missing_ok_true_logs_that_there_was_nothing_to_delete(self, tmp_path, caplog):
        """missing_ok=True で対象が無かったときは「削除しました」と書かない。"""
        missing = tmp_path / "ghost.xlsx"

        with caplog.at_level(logging.INFO, logger="comken.core.files.ops"):
            delete_file(missing, missing_ok=True)

        assert "ファイルを削除しました" not in caplog.text
        assert "見つかりません" in caplog.text


class TestCopyToLocalIfLarge:
    """copy_to_local_if_large の境界テスト。

    ExcelBase / ExcelCOMHandler が共通で使うため、ここで境界を固める。
    """

    def test_returns_original_when_under_threshold(self, tmp_path):
        """閾値未満ならコピーせず元のパスを返し、tmp は None。"""
        src = tmp_path / "small.xlsx"
        src.write_bytes(b"x" * 100)

        working, tmp = copy_to_local_if_large(src, threshold_mb=1)

        assert working == src
        assert tmp is None
        assert src.exists()

    def test_copies_when_above_threshold(self, tmp_path):
        """閾値を超えていればコピーし、tmp が作られる。"""
        src = tmp_path / "big.xlsx"
        src.write_bytes(b"x" * (2 * 1024 * 1024))  # 2 MB

        working, tmp = copy_to_local_if_large(src, threshold_mb=1)

        assert working != src
        assert tmp == working
        assert tmp.exists()
        assert tmp.stat().st_size == src.stat().st_size
        # 呼び出し側が所有者なのでこちらでは消さない
        assert tmp.exists()

    def test_boundary_equal_to_threshold_does_not_copy(self, tmp_path):
        """ちょうど閾値のサイズはコピーしない（``>`` の判定）。"""
        src = tmp_path / "edge.xlsx"
        one_mib = 1024 * 1024
        src.write_bytes(b"x" * one_mib)

        working, tmp = copy_to_local_if_large(src, threshold_mb=1)

        assert working == src
        assert tmp is None

    def test_threshold_zero_disables_copy(self, tmp_path):
        """``threshold_mb=0`` はオプトアウト用。確実に元のまま返す。"""
        src = tmp_path / "huge.xlsx"
        src.write_bytes(b"x" * (10 * 1024 * 1024))  # 10 MB

        working, tmp = copy_to_local_if_large(src, threshold_mb=0)

        assert working == src
        assert tmp is None

    def test_negative_threshold_forces_copy_regardless_of_size(self, tmp_path):
        """``threshold_mb`` に負値を渡すとサイズに関係なく常にコピーされる。

        ``local_copy=True`` を「強制コピー」の意味で使う呼び出し側
        （``Excel(engine='com', local_copy=True)`` 経由）が ``-1`` を渡す
        内部プロトコルに使う。``threshold_mb=0`` は「コピー無効」という
        別の意味なので、``-1`` で区別している。
        """
        src = tmp_path / "tiny.xlsx"
        src.write_bytes(b"")  # 0バイト

        working, tmp = copy_to_local_if_large(src, threshold_mb=-1)

        assert working != src
        assert tmp == working

    def test_returns_path_objects(self, tmp_path):
        """返り値はどちらも Path オブジェクト（呼び出し側の簡潔さのため）。"""
        # 閾値未満
        small = tmp_path / "s.xlsx"
        small.write_bytes(b"x")
        working, tmp = copy_to_local_if_large(small, threshold_mb=1)
        assert isinstance(working, Path)
        assert tmp is None

        # 閾値超え
        big = tmp_path / "b.xlsx"
        big.write_bytes(b"x" * (2 * 1024 * 1024))
        working2, tmp2 = copy_to_local_if_large(big, threshold_mb=1)
        assert isinstance(working2, Path)
        assert isinstance(tmp2, Path)

    def test_copy_failure_removes_reserved_temp_file(self, tmp_path):
        """コピー失敗時は名前を確保済みの一時ファイルを残さない。"""
        src = tmp_path / "big.xlsx"
        src.write_bytes(b"x" * (2 * 1024 * 1024))

        with (
            patch("comken.core.files.ops.shutil.copy2", side_effect=OSError("copy failed")),
            patch("comken.core.files.ops.new_excel_working_copy_path") as new_working_copy_path,
        ):
            reserved = tmp_path / "reserved.xlsx"
            reserved.touch()
            new_working_copy_path.return_value = reserved
            with pytest.raises(OSError, match="copy failed"):
                copy_to_local_if_large(src, threshold_mb=1)

        assert not reserved.exists()

    def test_clears_read_only_on_the_copy(self, tmp_path):
        """読み取り専用の元を写したコピーは、後から消せるようにしておく。"""
        src = tmp_path / "big.xlsx"
        src.write_bytes(b"x" * (2 * 1024 * 1024))
        src.chmod(stat.S_IREAD)
        working = None

        try:
            working, tmp = copy_to_local_if_large(src, threshold_mb=1)
            assert working.stat().st_mode & stat.S_IWRITE
            assert tmp == working
        finally:
            src.chmod(stat.S_IWRITE)
            if working is not None:
                # 検証後に残さない（読み取り専用だと消せないため）
                working.chmod(stat.S_IWRITE)
                working.unlink(missing_ok=True)


class TestAtomicWrite:
    """atomic_write() のテスト。"""

    def test_removes_a_read_only_temp_file(self, tmp_path):
        """一時ファイルが読み取り専用でも、後片付けで消せる。

        Windows では読み取り専用のファイルは消せないため、消す前に
        読み取り専用の属性を外す。属性を外さないと、残骸が残る。
        """
        target = tmp_path / "data.csv"

        with pytest.raises(RuntimeError), atomic_write(target) as tmp:
            tmp.write_text("途中", encoding="utf-8")
            tmp.chmod(stat.S_IREAD)
            raise RuntimeError("書き込み中に失敗")

        assert list(tmp_path.glob("~data*.csv")) == []


class TestLocalCopy:
    """local_copy() のテスト。"""

    def test_temp_file_name_starts_with_comken_copy(self, tmp_path):
        """一時コピーの名前は comken_copy_ で始まる（残骸を見分けるため）。"""
        src = tmp_path / "data.csv"
        src.write_text("data", encoding="utf-8")

        with local_copy(src) as tmp:
            assert tmp.name.startswith("comken_copy_")
            assert tmp.read_text(encoding="utf-8") == "data"

    def test_clears_read_only_on_the_copy(self, tmp_path):
        """読み取り専用の元を写したコピーは、後から消せるようにしておく。"""
        src = tmp_path / "data.csv"
        src.write_text("data", encoding="utf-8")
        src.chmod(stat.S_IREAD)
        copied = None

        try:
            with local_copy(src) as tmp:
                copied = tmp
                assert tmp.stat().st_mode & stat.S_IWRITE
        finally:
            src.chmod(stat.S_IWRITE)
            if copied is not None and copied.exists():
                copied.chmod(stat.S_IWRITE)
                copied.unlink(missing_ok=True)

    def test_cleanup_failure_does_not_hide_the_original_error(self, tmp_path, monkeypatch):
        """後片付けで消せなくても、with の中で起きたエラーはそのまま出す。"""
        src = tmp_path / "data.csv"
        src.write_text("data", encoding="utf-8")
        monkeypatch.setattr("comken.core.files.ops.LOCAL_COPY_RELEASE_TIMEOUT_SECONDS", 0.2)
        monkeypatch.setattr("comken.core.files.ops.LOCAL_COPY_RELEASE_INTERVAL_SECONDS", 0.05)

        temp_dir = Path(tempfile.gettempdir()).resolve()
        real_unlink = Path.unlink

        def fake_unlink(self, *args, **kwargs):
            if self.parent.resolve() == temp_dir:
                raise PermissionError("別のプロセスが使用中です")
            return real_unlink(self, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", fake_unlink)

        with pytest.raises(RuntimeError, match="元のエラー"), local_copy(src):
            raise RuntimeError("元のエラー")


class TestCleanupStaleTmp:
    """cleanup_stale_tmp() のテスト。"""

    def test_keeps_files_that_are_not_temporary(self, tmp_path):
        """一時ファイルの形じゃないファイル（~売上.控え.csv）は消さない。"""
        target = tmp_path / "売上.csv"
        keep = tmp_path / "~売上.控え.csv"
        keep.write_text("人のファイル", encoding="utf-8")
        os.utime(keep, (0, 0))

        cleanup_stale_tmp(target)

        assert keep.exists()

    def test_keeps_a_file_with_a_date_in_the_name(self, tmp_path):
        """日付8桁は16進としても読めるが、人のファイルなので消さない。"""
        keep = tmp_path / "~売上.20261216.csv"
        keep.write_text("人のファイル", encoding="utf-8")
        os.utime(keep, (0, 0))

        cleanup_stale_tmp(tmp_path / "売上.csv")

        assert keep.exists()

    def test_removes_the_orphan_of_the_current_naming(self, tmp_path):
        """atomic_write の命名（~{stem}.{32桁の16進}{suffix}）の残骸は消える。"""
        target = tmp_path / "売上.csv"
        orphan = tmp_path / f"~売上.{'a' * 32}.csv"
        orphan.write_text("残骸", encoding="utf-8")
        os.utime(orphan, (0, 0))

        cleanup_stale_tmp(target)

        assert not orphan.exists()

    def test_brackets_in_the_name_are_treated_as_characters(self, tmp_path):
        """ファイル名に [] があっても、残骸を拾い、人のファイルは消さない。

        glob の ``[]`` は「文字の集合」の意味になるため、そのままでは
        ``~data[2024].<乱数>.csv`` のような残骸を拾えない。
        """
        target = tmp_path / "data[2024].csv"
        orphan = tmp_path / f"~data[2024].{'b' * 32}.csv"
        orphan.write_text("残骸", encoding="utf-8")
        os.utime(orphan, (0, 0))
        # glob の [2024] にマッチしてしまう人のファイル
        other = tmp_path / "~data2.cccc.csv"
        other.write_text("人のファイル", encoding="utf-8")
        os.utime(other, (0, 0))

        cleanup_stale_tmp(target)

        assert not orphan.exists()
        assert other.exists()


class TestDownloadDir:
    """DownloadDir のテスト。

    ブラウザダウンロード用の一時フォルダの作成・完了待ち・削除を確認する。
    """

    def test_creates_temp_dir(self):
        """インスタンス化すると一時フォルダが作成される。"""
        dl = DownloadDir()
        try:
            assert dl.path.is_dir()
        finally:
            dl.remove()

    def test_fspath_allows_path_conversion(self):
        """os.PathLike として Path() にそのまま渡せる。"""
        from pathlib import Path

        dl = DownloadDir()
        try:
            assert Path(dl) == dl.path
        finally:
            dl.remove()

    def test_wait_returns_completed_files(self):
        """ダウンロード中ファイルがなければ、完了ファイルの一覧を返す。"""
        dl = DownloadDir()
        try:
            target = dl.path / "report.xlsx"
            target.touch()

            assert dl.wait(timeout=3) == [target]
        finally:
            dl.remove()

    def test_wait_called_twice_returns_same_file_again(self):
        """wait()は作成時点のファイルしか除外しないため、2回目も同じファイルを再検出する(既知の制約)。"""
        dl = DownloadDir()
        try:
            target = dl.path / "report.xlsx"
            target.touch()

            first = dl.wait(timeout=3)
            second = dl.wait(timeout=3)

            assert first == [target]
            assert second == [target]
        finally:
            dl.remove()

    def test_wait_times_out_when_in_progress(self):
        """.crdownload が残っている間は完了とみなさず、タイムアウトする。"""
        dl = DownloadDir()
        try:
            (dl.path / "report.xlsx.crdownload").touch()

            with pytest.raises(BrowserError):
                dl.wait(timeout=1)
        finally:
            dl.remove()

    def test_resolves_relative_path_to_absolute(self, tmp_path, monkeypatch):
        """相対パスで指定しても、絶対パスへ解決される(ブラウザ側の作業ディレクトリずれ対策)。"""
        monkeypatch.chdir(tmp_path)

        dl = DownloadDir(path="downloads")

        assert dl.path.is_absolute()
        assert dl.path == (tmp_path / "downloads").resolve()

    def test_wait_ignores_old_temp_file(self, tmp_path):
        """作成前からある一時ファイルは新しいダウンロードを妨げない。"""
        target = tmp_path / "downloads"
        target.mkdir()
        (target / "old.tmp").touch()
        dl = DownloadDir(path=target)
        completed = target / "report.xlsx"
        completed.touch()

        assert dl.wait(timeout=1) == [completed]

    def test_remove_deletes_dir(self):
        """remove() でフォルダごと削除される。"""
        dl = DownloadDir()
        dl.remove()

        assert not dl.path.exists()

    def test_with_block_auto_removes_temp_dir(self):
        """with を抜けると一時フォルダは自動削除される（消し忘れ防止）。"""
        with DownloadDir() as dl:
            assert dl.path.is_dir()

        assert not dl.path.exists()

    def test_with_block_keeps_specified_path(self, tmp_path):
        """path 指定した固定フォルダは with を抜けても削除されない。"""
        target = tmp_path / "downloads"
        with DownloadDir(path=target) as dl:
            (dl.path / "report.xlsx").touch()

        assert target.exists()
        assert (target / "report.xlsx").exists()


class TestDownloadDirFixedPath:
    """path で固定フォルダを指定した場合の DownloadDir のテスト。

    セッションごとの割り当て（どのフォルダを使うか）は test_browser.py で確認する。
    """

    def test_uses_specified_path(self, tmp_path):
        """path 指定で既存フォルダをそのまま使えることを確認する。"""
        target = tmp_path / "downloads"

        dl = DownloadDir(path=target)

        assert dl.path == target
        assert target.is_dir()  # なければ作成される

    def test_wait_ignores_preexisting_files(self, tmp_path):
        """path 指定時、作成前からあったファイルは完了対象にならないことを確認する。"""
        old_file = tmp_path / "前回のダウンロード.xlsx"
        old_file.touch()

        dl = DownloadDir(path=tmp_path)
        new_file = tmp_path / "今回のダウンロード.xlsx"
        new_file.touch()

        assert dl.wait(timeout=3) == [new_file]

    def test_wait_times_out_when_only_old_files(self, tmp_path):
        """path 指定時、前回のファイルしかなければタイムアウトすることを確認する。"""
        (tmp_path / "前回のダウンロード.xlsx").touch()

        dl = DownloadDir(path=tmp_path)

        with pytest.raises(BrowserError):
            dl.wait(timeout=1)

    def test_remove_skips_specified_path_with_warning(self, tmp_path, caplog):
        """path 指定した固定フォルダは remove() で削除されず、警告が出ることを確認する。"""
        target = tmp_path / "downloads"
        dl = DownloadDir(path=target)

        dl.remove()

        assert target.exists()
        assert "削除しません" in caplog.text

    def test_remove_force_deletes_specified_path(self, tmp_path):
        """force=True なら path 指定した固定フォルダも削除されることを確認する。"""
        target = tmp_path / "downloads"
        dl = DownloadDir(path=target)

        dl.remove(force=True)

        assert not target.exists()


class TestDiffRow:
    """diff_row（1行同士の差分）のテスト。"""

    def test_returns_changed_columns(self):
        """値が異なる列だけが {列名: (変更前, 変更後)} で返ることを確認する。"""
        before = {"注文番号": "A001", "金額": "1000", "担当者": "山田"}
        after = {"注文番号": "A001", "金額": "2000", "担当者": "山田"}

        assert diff_row(before, after) == {"金額": ("1000", "2000")}

    def test_returns_empty_when_same(self):
        """差分がなければ空の辞書が返ることを確認する（if で判定できる）。"""
        row = {"注文番号": "A001", "金額": "1000"}
        assert diff_row(row, dict(row)) == {}

    def test_csv_string_equals_excel_number(self):
        """CSV の "1000" と Excel の 1000 / 1000.0 は差分にならないことを確認する。"""
        before = {"金額": "1000", "数量": "5"}
        after = {"金額": 1000.0, "数量": 5}

        assert diff_row(before, after) == {}

    def test_none_equals_empty_string(self):
        """Excel の空セル（None）と CSV の空文字（""）は、Table に入れた時点で同じ ``""`` になり、
        差分にならないことを確認する。"""
        csv_table = Table(["id", "備考"], [{"id": "1", "備考": ""}])
        excel_table = Table(["id", "備考"], [{"id": "1", "備考": None}])

        assert excel_table.to_rows() == [{"id": "1", "備考": ""}]
        assert csv_table.diff(excel_table, key="id").changed.to_rows() == []

    def test_column_only_in_one_side(self):
        """片方にしかない列は、もう片方を空文字 ``""`` として差分になることを確認する。"""
        before = {"注文番号": "A001"}
        after = {"注文番号": "A001", "金額": "1000"}

        assert diff_row(before, after) == {"金額": ("", "1000")}


class TestDiffRows:
    """Table.diff()（表どうしの差分）のテスト。"""

    def test_detects_added_removed_changed(self):
        """追加・削除・変更をそれぞれ検出することを確認する。"""
        before = Table(
            ["社員番号", "氏名"],
            [
                {"社員番号": "001", "氏名": "山田"},
                {"社員番号": "002", "氏名": "佐藤"},
            ],
        )
        after = Table(
            ["社員番号", "氏名"],
            [
                {"社員番号": "001", "氏名": "山田太郎"},  # 変更
                {"社員番号": "003", "氏名": "鈴木"},  # 追加（002 は削除）
            ],
        )

        result = before.diff(after, key="社員番号")

        assert result.added == [{"社員番号": "003", "氏名": "鈴木"}]
        assert result.removed == [{"社員番号": "002", "氏名": "佐藤"}]
        assert result.changed.to_rows() == [
            {"社員番号": "001", "列": "氏名", "変更前": "山田", "変更後": "山田太郎"}
        ]

    def test_no_diff_returns_empty_result(self):
        """同じデータなら added / removed / changed すべて空になることを確認する。"""
        rows = [{"社員番号": "001", "氏名": "山田"}]

        before = Table(["社員番号", "氏名"], rows)
        after = Table(["社員番号", "氏名"], [dict(r) for r in rows])

        result = before.diff(after, key="社員番号")

        assert result.added == []
        assert result.removed == []
        assert result.changed == []

    def test_key_matches_across_csv_and_excel(self):
        """CSV の "1001" と Excel の 1001.0 がキーとして突合できることを確認する。"""
        before = Table(
            ["注文番号", "金額"],
            [{"注文番号": "1001", "金額": "1000"}],  # CSV（全部 str）
        )
        after = Table(
            ["注文番号", "金額"],
            [{"注文番号": 1001.0, "金額": 2000}],  # Excel（数値）
        )

        result = before.diff(after, key="注文番号")

        assert result.added == []
        assert result.removed == []
        assert result.changed.to_rows() == [
            {"注文番号": "1001", "列": "金額", "変更前": "1000", "変更後": 2000}
        ]

    def test_missing_key_column_raises(self):
        """key で指定した列が存在しないと ColumnNotFoundError になることを確認する。"""
        rows = [{"注文番号": "A001"}]

        before = Table(["注文番号"], rows)
        after = Table(["注文番号"], rows)

        with pytest.raises(ColumnNotFoundError, match="キー列"):
            before.diff(after, key="社員番号")

    def test_duplicate_key_raises_on_either_side(self):
        """正規化後のキーが重複していたら TableDuplicateKeyError になることを確認する。

        ``Table.diff()`` は ``Table.index()`` と同じく例外で止める
        （どちらの表でも）。
        """
        before = Table(
            ["社員番号", "氏名"],
            [{"社員番号": "001", "氏名": "山田"}, {"社員番号": "001", "氏名": "山田2"}],
        )
        after = Table(["社員番号", "氏名"], [{"社員番号": "001", "氏名": "別"}])

        with pytest.raises(TableDuplicateKeyError):
            before.diff(after, key="社員番号")

    def test_duplicate_key_on_other_side_raises(self):
        """other 側でも重複していたら TableDuplicateKeyError になることを確認する。"""
        before = Table(["社員番号", "氏名"], [{"社員番号": "001", "氏名": "山田"}])
        after = Table(
            ["社員番号", "氏名"],
            [{"社員番号": "001", "氏名": "別1"}, {"社員番号": "001", "氏名": "別2"}],
        )

        with pytest.raises(TableDuplicateKeyError):
            before.diff(after, key="社員番号")

    def test_blank_keys_go_to_removed_and_added(self) -> None:
        """両方の表に空キー行があると、``added`` / ``removed`` に1行ずつ入り、
        ``changed`` には何も出ない。
        """
        before = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "山田"},
                {"id": "", "name": "before空"},
            ],
        )
        after = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "山田"},
                {"id": "", "name": "after空"},
            ],
        )

        result = before.diff(after, key="id")

        assert result.added.to_rows() == [{"id": "", "name": "after空"}]
        assert result.removed.to_rows() == [{"id": "", "name": "before空"}]
        assert result.changed == []

    def test_blank_key_rows_are_not_duplicate_checked(self) -> None:
        """同じ表に空キー行が複数あっても ``TableDuplicateKeyError`` にならない。"""
        before = Table(
            ["id", "name"],
            [
                {"id": "", "name": "空1"},
                {"id": "", "name": "空2"},
                {"id": "", "name": "空3"},
            ],
        )
        after = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "山田"},
                {"id": "", "name": "after空"},
            ],
        )

        # エラーにならず、空キー行が ``removed`` / ``added`` に流れる
        result = before.diff(after, key="id")
        assert result.removed.to_rows() == [
            {"id": "", "name": "空1"},
            {"id": "", "name": "空2"},
            {"id": "", "name": "空3"},
        ]
        # ``001`` は ``before`` に無く、空キー行は索引に入らないため ``added`` 側
        assert result.added.to_rows() == [
            {"id": "001", "name": "山田"},
            {"id": "", "name": "after空"},
        ]
        assert result.changed == []

    def test_none_and_whitespace_keys_are_treated_as_blank(self) -> None:
        """``None`` のキーも空白だけのキーも空キー扱い。``Table`` 構築時に ``None`` は
        ``""`` にそろうが、空白だけのキー（``"   "``）は ``""`` にそろわない。
        ただし ``normalize()`` 後の値で空キー判定するため、両方とも ``removed`` 側へ流れる。
        """
        before = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "山田"},
                {"id": None, "name": "Noneキー"},  # Table 構築時に "" にそろう
                {"id": "   ", "name": "空白キー"},  # "   " のまま（normalize で空扱い）
            ],
        )
        after = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "山田"},
                {"id": "", "name": "after空"},
            ],
        )

        result = before.diff(after, key="id")

        # 空キー行は全部 ``removed`` 側、``after`` の空キー行は ``added`` 側
        # 空白だけのキーは ``Table`` 構築時にそのまま保持される（``""`` にはそろわない）
        assert result.removed.to_rows() == [
            {"id": "", "name": "Noneキー"},
            {"id": "   ", "name": "空白キー"},
        ]
        assert result.added.to_rows() == [{"id": "", "name": "after空"}]
        assert result.changed == []

    def test_blank_keys_keep_original_row_order_when_mixed(self) -> None:
        """空キー行と通常の未一致行が混ざったとき、``added`` / ``removed`` は元表の行順。"""
        before = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "a"},
                {"id": "", "name": "before空1"},
                {"id": "002", "name": "b"},
                {"id": "", "name": "before空2"},
            ],
        )
        after = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "a"},
                {"id": "003", "name": "c"},
                {"id": "", "name": "after空1"},
                {"id": "", "name": "after空2"},
            ],
        )

        result = before.diff(after, key="id")

        # ``before`` の行順のまま: 空1 → 002 → 空2
        assert result.removed.to_rows() == [
            {"id": "", "name": "before空1"},
            {"id": "002", "name": "b"},
            {"id": "", "name": "before空2"},
        ]
        # ``after`` の行順のまま: 003 → 空1 → 空2
        assert result.added.to_rows() == [
            {"id": "003", "name": "c"},
            {"id": "", "name": "after空1"},
            {"id": "", "name": "after空2"},
        ]
        assert result.changed == []

    def test_non_blank_duplicate_keys_still_raise(self) -> None:
        """空でないキーの重複は今まで通り ``TableDuplicateKeyError``。"""
        before = Table(
            ["id", "name"],
            [
                {"id": "001", "name": "a"},
                {"id": "", "name": "空1"},  # 空キーは除外
                {"id": "001", "name": "b"},  # 空でないキーが重複
            ],
        )
        after = Table(["id", "name"], [{"id": "001", "name": "x"}])

        with pytest.raises(TableDuplicateKeyError):
            before.diff(after, key="id")


class TestIndexByKey:
    """`comken.core.table.diff.index_by_key`（索引 / diff() / transfer_from() 共通部品）。"""

    def test_excludes_blank_keys(self) -> None:
        """空キー行（``normalize`` 後に ``""``）は索引に入らない。"""
        rows = [
            {"id": "1", "name": "a"},
            {"id": "", "name": "空"},
            {"id": "2", "name": "b"},
        ]
        index = index_by_key(rows, ["id"])
        assert len(index) == 2
        assert ("1",) in index
        assert ("2",) in index
        assert ("",) not in index

    def test_blank_keys_are_not_duplicate_checked(self) -> None:
        """空キー行が複数あっても ``TableDuplicateKeyError`` にならない。"""
        rows = [
            {"id": "", "name": "空1"},
            {"id": "", "name": "空2"},
            {"id": "", "name": "空3"},
        ]
        index = index_by_key(rows, ["id"])
        # 索引には入らない（空キー行は除外される）ので重複検査も走らない
        assert index == {}

    def test_normalizes_key(self) -> None:
        """キーは ``normalize`` でそろえて索引化する（同じキーなら重複エラー）。"""
        rows = [{"id": " 1001 ", "name": "a"}, {"id": "１００1", "name": "b"}]
        # strip と NFKC で両方とも "1001" になるので重複扱い
        with pytest.raises(TableDuplicateKeyError):
            index_by_key(rows, ["id"])

    def test_does_not_normalize_case(self) -> None:
        """大文字小文字は区別する（NFKC は小文字化しない）。"""
        rows = [{"id": "A001", "name": "a"}, {"id": "a001", "name": "b"}]
        index = index_by_key(rows, ["id"])
        # 大文字小文字が違うので別キー
        assert len(index) == 2

    def test_supports_composite_key(self) -> None:
        """複合キー（複数列）をタプルにして索引化する。"""
        rows = [
            {"group": "A", "id": "1", "name": "a"},
            {"group": "A", "id": "2", "name": "b"},
            {"group": "B", "id": "1", "name": "c"},
        ]
        index = index_by_key(rows, ["group", "id"])
        assert ("A", "1") in index
        assert ("A", "2") in index
        assert ("B", "1") in index
        assert len(index) == 3

    def test_composite_key_partial_blank_is_excluded(self) -> None:
        """複合キーは 1 要素でも空なら索引に入らない。"""
        rows = [
            {"group": "", "id": "1", "name": "a"},
            {"group": "A", "id": "", "name": "b"},
            {"group": "A", "id": "1", "name": "c"},
        ]
        index = index_by_key(rows, ["group", "id"])
        assert len(index) == 1
        assert ("A", "1") in index

    def test_duplicate_raises_in_composite_key(self) -> None:
        """複合キーが重複していたら TableDuplicateKeyError（key は ``,`` で連結）。"""
        rows = [
            {"group": "A", "id": "1", "name": "a"},
            {"group": "A", "id": "1", "name": "b"},
        ]
        with pytest.raises(TableDuplicateKeyError) as exc_info:
            index_by_key(rows, ["group", "id"])
        # メッセージに重複キー（"A,1"）が含まれる
        assert "A,1" in str(exc_info.value)


class TestIsTrueWord:
    """is_true_word（"true" 表記の共通判定）のテスト。

    config.ini の bool 変換（tests/test_config.py の TestBoolConversion）と
    Excel 管理表の「有効」列判定（report_master.py の _to_bool）が、
    ここで同じ判定を共有している。
    """

    @pytest.mark.parametrize("text", ["true", "True", "TRUE", "  true  "])
    def test_true_variants_are_true(self, text):
        """大文字小文字・前後の空白違いも "true" と認識することを確認する。"""
        assert is_true_word(text) is True

    @pytest.mark.parametrize("text", ["false", "yes", "1", "on", "有効", "○", ""])
    def test_other_words_are_not_true(self, text):
        """ "true" 以外の語（config.ini の false、Excel の日本語表記など）は False を確認する。"""
        assert is_true_word(text) is False


class TestIsEnabledMark:
    """is_enabled_mark（Excel / CSV の管理表セル用 "有効" 判定）のテスト。

    soql-collector / report_master の ``"○"``/``"有効"`` 判定を共通化したもの。
    ``is_true_word`` とは語集合が違う（``"1"`` / ``"yes"`` / ``"on"`` /
    ``"○"`` / ``"有効"`` / ``"はい"`` を含む／ ``is_true_word("1") is False``）。
    """

    @pytest.mark.parametrize(
        "value",
        [
            "有効",
            " 有効 ",  # 前後の半角空白
            "　有効　",  # 前後の全角空白
            "○",
            "○ ",
            "o",
            "O",  # 大文字
            "YES",  # 大文字
            "1",
            "on",  # 警告のテストデータとして
            "ON",
            "はい",
            "True",
            "true",
            " TRUE ",
        ],
    )
    def test_truthy_variants_are_true(self, value):
        """有効語の各表記（大文字・全角空白付き含む）が True になることを確認する。"""
        assert is_enabled_mark(value) is True, value

    @pytest.mark.parametrize(
        "value",
        [
            "×",
            " ✕ ",
            "無効",
            " 無効 ",
            "no",
            "0",
            "off",
            "いいえ",
            "",
            " ",
            " 　",
            "Truely",  # "true" の部分一致
            "有効x",  # 余計な文字が付いた
            "abc",
        ],
    )
    def test_falsy_variants_are_false(self, value):
        """無効語・空文字・ノイズ文字付きが False になることを確認する。"""
        assert is_enabled_mark(value) is False, value

    @pytest.mark.parametrize(
        "value,expected",
        [
            (True, True),
            (False, False),
            (1, True),
            (0, False),
            (2, False),
            (-1, False),
        ],
    )
    def test_bool_and_int(self, value, expected):
        """bool はそのまま、 int は ``1`` だけ True になることを確認する。"""
        assert is_enabled_mark(value) is expected

    def test_none_is_false(self):
        """``None`` は False になることを確認する（セルの空白対策）。"""
        assert is_enabled_mark(None) is False

    def test_is_true_word_does_not_treat_one_as_true(self):
        """``is_true_word("1")`` が ``False`` のままであることを確認する。

        config.ini の ``1`` を bool 化しないための既存仕様。 ``is_enabled_mark``
        が ``"1"`` を True にしても、 ``is_true_word`` 側の挙動は壊さないこと
        （``Config`` の ``parse_value`` が ``is_true_word`` を使うため）。
        """
        assert is_true_word("1") is False


class TestNormalize:
    """normalize（NFKC テキスト正規化）のテスト。"""

    def test_zenkaku_alphanumeric_to_hankaku(self):
        """全角英数字が半角に変換されることを確認する。"""
        assert normalize("ＡＢＣ１２３") == "ABC123"

    def test_zenkaku_symbol_to_hankaku(self):
        """全角括弧・句点が半角に変換されることを確認する。"""
        assert normalize("（株）") == "(株)"
        assert normalize("１．２") == "1.2"

    def test_hankaku_kana_to_zenkaku(self):
        """半角カタカナが全角カタカナに変換されることを確認する。"""
        assert normalize("ｱｲｳｴｵ") == "アイウエオ"

    def test_hankaku_dakuten_merged(self):
        """半角の濁点付き文字（ｶﾞ）が全角（ガ）に変換されることを確認する。"""
        assert normalize("ｶﾞｷﾞ") == "ガギ"

    def test_already_normalized_unchanged(self):
        """すでに正規化済みの文字列はそのまま返ることを確認する。"""
        assert normalize("ABC山田太郎") == "ABC山田太郎"


class TestRemoveSpaces:
    """remove_spaces（全スペース除去）のテスト。"""

    def test_removes_all_spaces(self):
        """半角・全角スペースがすべて除去されることを確認する。"""
        assert remove_spaces("０３－１２３４　５６７８") == "０３－１２３４５６７８"

    def test_removes_tabs(self):
        """タブも除去されることを確認する。"""
        assert remove_spaces("A\tB") == "AB"


class TestWait:
    """wait（待機ユーティリティ）のテスト。"""

    def test_until_returns_true_when_condition_met(self):
        """until() は条件が満たされると True を返すことを確認する。"""
        counter = [0]

        def condition():
            counter[0] += 1
            return counter[0] >= 3

        assert wait_until(condition, timeout=5, interval=0.01) is True

    def test_until_returns_false_on_timeout(self):
        """until() はタイムアウトすると False を返すことを確認する（エラーではない）。"""
        result = wait_until(lambda: False, timeout=0.05, interval=0.01)
        assert result is False

    def test_until_checks_at_least_once(self):
        """timeout=0 でも条件は最低1回確認されることを確認する。"""
        assert wait_until(lambda: True, timeout=0) is True


class TestPaths:
    """Paths（パス定数）のテスト。"""

    def test_downloads_is_absolute_and_exists(self):
        """downloads() が実在する絶対パスを返すことを確認する（レジストリから解決）。"""
        result = Paths.downloads()
        assert result.is_absolute()
        assert result.is_dir()

    def test_desktop_is_absolute_and_exists(self):
        """desktop() が実在する絶対パスを返すことを確認する（OneDrive リダイレクト対応）。"""
        result = Paths.desktop()
        assert result.is_absolute()
        assert result.is_dir()

    def test_shell_folder_falls_back_on_missing_value(self, tmp_path):
        """レジストリに値がない場合はデフォルトにフォールバックすることを確認する。"""
        from comken.toolbox.windows.paths import _read_shell_folder

        assert _read_shell_folder("存在しない値名", tmp_path) == tmp_path


class TestProjectDir:
    """project_dir() の挙動を固める。

    利用側に `Path(__file__).parent` を書かせないための関数。
    呼ぶ場所（main.py でも src/run.py でも）に関係なく、
    実行したスクリプトの場所を返すことがこの関数の値打ち。
    """

    def test_returns_directory_of_the_executed_script(self, tmp_path, monkeypatch):
        """sys.argv[0] のフォルダを返す。"""
        script = tmp_path / "main.py"
        script.touch()
        monkeypatch.setattr(sys, "argv", [str(script)])

        assert project_dir() == tmp_path.resolve()

    def test_is_independent_of_the_current_directory(self, tmp_path, monkeypatch):
        """カレントディレクトリを移動しても結果が変わらない。

        `実行.bat` はプロジェクト直下から動かすが、RPA 基盤や
        タスクスケジューラ経由だとカレントが別の場所になることがある。
        """
        script = tmp_path / "main.py"
        script.touch()
        other = tmp_path / "別のフォルダ"
        other.mkdir()
        monkeypatch.setattr(sys, "argv", [str(script)])
        monkeypatch.chdir(other)

        assert project_dir() == tmp_path.resolve()

    def test_python_m_returns_the_current_directory_not_the_package_directory(self, tmp_path):
        """``python -m パッケージ名`` で動かしたら、パッケージのフォルダではなくカレントを返す。

        このとき ``sys.argv[0]`` は、パッケージの ``__main__.py`` の絶対パスになる。
        """
        package = tmp_path / "pkgroot" / "mytool"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "__main__.py").write_text(
            "from comken.core.files.ops import project_dir\nprint(project_dir())\n",
            encoding="utf-8",
        )
        work = tmp_path / "work"
        work.mkdir()
        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(tmp_path / "pkgroot"), str(_ROOT)]),
            "PYTHONIOENCODING": "utf-8",
        }

        result = subprocess.run(
            [sys.executable, "-m", "mytool"],
            cwd=work,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert Path(result.stdout.strip()).resolve() == work.resolve()

    def test_script_named_dunder_main_run_directly_returns_its_folder(self, tmp_path):
        """``-m`` でなく ``python フォルダ/__main__.py`` で直接動かしたら、そのフォルダを返す。"""
        script = tmp_path / "__main__.py"
        script.write_text(
            "from comken.core.files.ops import project_dir\nprint(project_dir())\n",
            encoding="utf-8",
        )
        env = {**os.environ, "PYTHONPATH": str(_ROOT), "PYTHONIOENCODING": "utf-8"}

        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=tmp_path.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert Path(result.stdout.strip()).resolve() == tmp_path.resolve()

    def test_returns_absolute_path_for_relative_argv(self, tmp_path, monkeypatch):
        """argv が相対パスでも絶対パスを返す（そのまま連結して使えるように）。"""
        script = tmp_path / "main.py"
        script.touch()
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["main.py"])

        result = project_dir()

        assert result.is_absolute()
        assert result == tmp_path.resolve()

    def test_relative_path_in_a_subfolder_returns_that_folder(self, tmp_path, monkeypatch):
        """相対パスで起動されたら、カレントを基準に解決したフォルダを返す。"""
        script = tmp_path / "src" / "run.py"
        script.parent.mkdir()
        script.touch()
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["src/run.py"])

        assert project_dir() == (tmp_path / "src").resolve()

    def test_relative_path_without_the_file_returns_the_current_directory(
        self, tmp_path, monkeypatch
    ):
        """相対パスのファイルが見つからないときは、カレントを返す。"""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["run.py"])

        assert project_dir() == tmp_path.resolve()

    def test_python_dash_m_module_returns_the_current_directory(self, tmp_path):
        """``python -m src.run`` で動かしたら、パッケージの中ではなくカレントを返す。

        ``__main__.py`` という名前でなかったため、``-m`` であることに
        気づけないと、パッケージのフォルダを返してしまう。
        """
        package = tmp_path / "pkgroot" / "src"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "run.py").write_text(
            "from comken.core.files.ops import project_dir\nprint(project_dir())\n",
            encoding="utf-8",
        )
        work = tmp_path / "work"
        work.mkdir()
        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(tmp_path / "pkgroot"), str(_ROOT)]),
            "PYTHONIOENCODING": "utf-8",
        }

        result = subprocess.run(
            [sys.executable, "-m", "src.run"],
            cwd=work,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert Path(result.stdout.strip()).resolve() == work.resolve()
