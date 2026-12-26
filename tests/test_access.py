"""Access COM 操作の配線をモックで検証する。"""

import inspect
import logging
import os
import stat
import threading
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from comken import dry_run
from comken.core.files import ops
from comken.exceptions import AccessError, UnsupportedFileSuffixError
from comken.toolbox.access import AccessDatabase
from comken.toolbox.access import handler as access_handler
from tests.file_times import set_created_seconds_ago

# Access の TempVars に入る日時はタイムゾーン無し（Access 側と同じ形のため）
_DAY_START = datetime(2026, 10, 1)  # noqa: DTZ001  # 業務日時として naive で扱う
_NEXT_DAY_START = datetime(2026, 10, 2)  # noqa: DTZ001  # 業務日時として naive で扱う
_AFTERNOON = datetime(2026, 10, 1, 12, 30, 45)  # noqa: DTZ001  # 業務日時として naive で扱う


def _hold_open_on_quit(access: MagicMock, release_after_seconds: float | None) -> None:
    """Quit() のあともコピーをつかみ続ける Access を真似る。

    実機の msaccess.exe は Quit() のあとしばらくファイルを手放さない。ファイルを
    開いたままにすると、Windows では削除が「別のプロセスが使用中」で失敗する。
    ``release_after_seconds`` 秒後に手放す（``None`` なら手放さない）。
    """

    def quit_but_keep_file() -> None:
        working_path = Path(access.OpenCurrentDatabase.call_args.args[0])
        handle = working_path.open("rb")
        access.held_handle = handle
        if release_after_seconds is not None:
            threading.Timer(release_after_seconds, handle.close).start()

    access.Quit.side_effect = quit_but_keep_file


def _database(tmp_path: Path) -> tuple[AccessDatabase, MagicMock]:
    path = tmp_path / "顧客.accdb"
    path.touch()
    access = MagicMock()
    with patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access):
        database = AccessDatabase(path, local_copy=False, backup=False)
    return database, access


def _set_sources(access: MagicMock, tables: list[str], queries: list[str] | None = None) -> None:
    queries = queries or []
    access.CurrentData.AllTables.Count = len(tables)
    access.CurrentData.AllQueries.Count = len(queries)
    access.CurrentData.AllTables.Item.side_effect = lambda index: MagicMock(Name=tables[index])
    access.CurrentData.AllQueries.Item.side_effect = lambda index: MagicMock(Name=queries[index])


class TestAccessDatabase:
    def test_default_opens_original_without_copy(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        access = MagicMock()

        with (
            patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access),
            AccessDatabase(path),
        ):
            pass

        access.OpenCurrentDatabase.assert_called_once_with(str(path.resolve()))

    def test_local_copy_opens_copy_and_removes_it(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        access = MagicMock()

        with (
            patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access),
            AccessDatabase(path, local_copy=True) as database,
        ):
            opened_path = Path(access.OpenCurrentDatabase.call_args.args[0])
            assert opened_path != path.resolve()
            assert opened_path.suffix == path.suffix
            assert opened_path.read_bytes() == b"database"
            assert database.path == path

        assert not opened_path.exists()

    def test_exception_removes_local_copy_and_lock_file(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        original_lock = tmp_path / "顧客.laccdb"
        original_lock.write_text("元のロック", encoding="utf-8")
        access = MagicMock()

        opened_path: Path | None = None
        lock_path: Path | None = None
        try:
            with (
                patch(
                    "comken.toolbox.access.handler.win32com.client.DispatchEx",
                    return_value=access,
                ),
                pytest.raises(RuntimeError),
                AccessDatabase(path, local_copy=True),
            ):
                opened_path = Path(access.OpenCurrentDatabase.call_args.args[0])
                lock_path = opened_path.with_suffix(".laccdb")
                lock_path.write_text("コピー側のロック", encoding="utf-8")
                raise RuntimeError("test")
        except RuntimeError:
            pass

        assert opened_path is not None
        assert lock_path is not None
        assert not opened_path.exists()
        assert not lock_path.exists()
        assert original_lock.read_text(encoding="utf-8") == "元のロック"

    def test_local_copy_false_opens_original_without_copy(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        access = MagicMock()

        with (
            patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access),
            AccessDatabase(path, local_copy=False, backup=False),
        ):
            pass

        access.OpenCurrentDatabase.assert_called_once_with(str(path.resolve()))
        assert list(tmp_path.iterdir()) == [path]

    def test_local_copy_false_backs_up_before_opening(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        backup_folder = tmp_path / "backup"
        access = MagicMock()

        def assert_backup_exists(_database_path):
            backups = list(backup_folder.glob("*.accdb"))
            assert len(backups) == 1
            assert backups[0].read_bytes() == b"database"

        access.OpenCurrentDatabase.side_effect = assert_backup_exists
        with (
            patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access),
            AccessDatabase(path, local_copy=False, backup=True, backup_dir=backup_folder),
        ):
            pass

    def test_default_does_not_create_backup_folder(self, tmp_path):
        """backup を書かずに元 DB を直接開いても、控えのフォルダを作らない。"""
        path = tmp_path / "顧客.accdb"
        path.touch()
        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=False),
        ):
            pass
        assert not (tmp_path / "backup").exists()

    def test_local_copy_does_not_back_up(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        backup_folder = tmp_path / "backup"
        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=True),
        ):
            pass
        assert not backup_folder.exists()

    def test_backup_false_does_not_back_up(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        backup_folder = tmp_path / "backup"
        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=False, backup=False),
        ):
            pass
        assert not backup_folder.exists()

    def test_backup_false_keeps_existing_backups(self, tmp_path):
        """控えを作らないときは控えのフォルダを触らない（以前の控えを消さない）。"""
        path = tmp_path / "顧客.accdb"
        path.touch()
        backup_folder = tmp_path / "backup"
        backup_folder.mkdir()
        old_backup = backup_folder / "20260701_120000_顧客.accdb"
        old_backup.touch()
        fixed_now = datetime(2026, 7, 29, 15, 30, 45).astimezone()

        with (
            patch("comken.toolbox.access.handler.now", return_value=fixed_now),
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=False, backup=False),
        ):
            pass

        assert old_backup.exists()

    def test_backup_false_with_backup_days_raises(self, tmp_path):
        """日数を書いただけだと控えが無いことに気づけないので、その場で知らせる。"""
        path = tmp_path / "顧客.accdb"
        path.touch()

        with pytest.raises(ValueError, match="backup=True"):
            AccessDatabase(path, local_copy=False, backup=False, backup_days=7)

    def test_backup_false_with_backup_dir_raises(self, tmp_path):
        """置き場所を書いただけだと控えが無いことに気づけないので、その場で知らせる。"""
        path = tmp_path / "顧客.accdb"
        path.touch()

        with pytest.raises(ValueError, match="backup=True"):
            AccessDatabase(path, local_copy=False, backup=False, backup_dir=tmp_path / "backups")

    def test_backups_in_same_second_are_not_overwritten(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        backup_folder = tmp_path / "backups"
        fixed_now = datetime(2026, 7, 29, 15, 30, 45, tzinfo=UTC)
        for content in (b"database", b"database updated"):
            path.write_bytes(content)
            with (
                patch("comken.toolbox.access.handler.now", return_value=fixed_now),
                patch(
                    "comken.toolbox.access.handler.win32com.client.DispatchEx",
                    return_value=MagicMock(),
                ),
                AccessDatabase(
                    path,
                    local_copy=False,
                    backup=True,
                    backup_days=7,
                    backup_dir=backup_folder,
                ),
            ):
                pass
        assert sorted(item.name for item in backup_folder.iterdir()) == [
            "20260729_153045_顧客.accdb",
            "20260729_153045_顧客_2.accdb",
        ]

    def test_removes_only_expired_backups_for_same_database(self, tmp_path, caplog):
        path = tmp_path / "顧客.accdb"
        path.touch()
        backup_folder = tmp_path / "backups"
        backup_folder.mkdir()
        old_same = backup_folder / "20260701_120000_顧客.accdb"
        recent_same = backup_folder / "20260729_120000_顧客.accdb"
        old_other = backup_folder / "20260701_120000_顧客台帳.accdb"
        for item in (old_same, recent_same, old_other):
            item.touch()
        fixed_now = datetime(2026, 7, 29, 15, 30, 45).astimezone()
        # 更新日時ではなくファイル名の日時で判断することを確かめるため、更新日時は新しくしておく
        recent_timestamp = fixed_now.timestamp()
        for item in (old_same, recent_same, old_other):
            os.utime(item, (recent_timestamp, recent_timestamp))

        with (
            patch("comken.toolbox.access.handler.now", return_value=fixed_now),
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            caplog.at_level(logging.INFO, logger="comken.toolbox.access.handler"),
            AccessDatabase(
                path, local_copy=False, backup=True, backup_days=7, backup_dir=backup_folder
            ),
        ):
            pass

        assert not old_same.exists()
        assert recent_same.exists()
        assert old_other.exists()
        assert "7日分残す設定に従い、期限切れの控えを1件削除しました" in caplog.text

    def test_default_keeps_only_new_backup(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        backup_folder = tmp_path / "backups"
        backup_folder.mkdir()
        (backup_folder / "20260729_120000_顧客.accdb").touch()
        fixed_now = datetime(2026, 7, 29, 15, 30, 45).astimezone()

        with (
            patch("comken.toolbox.access.handler.now", return_value=fixed_now),
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=False, backup=True, backup_dir=backup_folder),
        ):
            pass

        assert [item.name for item in backup_folder.iterdir()] == ["20260729_153045_顧客.accdb"]

    def test_backup_failure_keeps_old_backups(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        backup_folder = tmp_path / "backups"
        backup_folder.mkdir()
        old_backup = backup_folder / "20260701_120000_顧客.accdb"
        old_backup.write_bytes(b"old database")
        with (
            patch(
                "comken.toolbox.access.handler.shutil.copy2", side_effect=PermissionError("拒否")
            ),
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            pytest.raises(AccessError, match="更新を中止"),
        ):
            AccessDatabase(
                path, local_copy=False, backup=True, backup_days=0, backup_dir=backup_folder
            )
        assert old_backup.exists()

    def test_backup_of_stale_database_survives_next_run(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        stale_timestamp = (datetime.now(UTC) - timedelta(days=30)).timestamp()
        backup_folder = tmp_path / "backups"
        for content in (b"database", b"database updated"):
            path.write_bytes(content)
            os.utime(path, (stale_timestamp, stale_timestamp))
            with (
                patch(
                    "comken.toolbox.access.handler.win32com.client.DispatchEx",
                    return_value=MagicMock(),
                ),
                AccessDatabase(
                    path,
                    local_copy=False,
                    backup=True,
                    backup_days=7,
                    backup_dir=backup_folder,
                ),
            ):
                pass
        assert len(list(backup_folder.iterdir())) == 2

    def test_unchanged_database_is_not_backed_up_again(self, tmp_path, caplog):
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        backup_folder = tmp_path / "backups"
        backup_folder.mkdir()
        # 日数を過ぎた名前の控えでも、元 DB と同じなら唯一の控えとして残す
        old_backup = backup_folder / "20260701_120000_顧客.accdb"
        old_backup.write_bytes(b"database")
        source_stat = path.stat()
        os.utime(old_backup, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))

        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            caplog.at_level(logging.INFO, logger="comken.toolbox.access.handler"),
            AccessDatabase(path, local_copy=False, backup=True, backup_dir=backup_folder),
        ):
            pass

        assert list(backup_folder.iterdir()) == [old_backup]
        assert "前回の控えから変わっていないため" in caplog.text

    def test_changed_database_is_backed_up(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database updated")
        backup_folder = tmp_path / "backups"
        backup_folder.mkdir()
        old_backup = backup_folder / "20260701_120000_顧客.accdb"
        old_backup.write_bytes(b"database")
        source_stat = path.stat()
        # 更新日時が同じでもサイズが違えば変わったとみなす
        os.utime(old_backup, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))

        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=False, backup=True, backup_dir=backup_folder),
        ):
            pass

        backups = list(backup_folder.iterdir())
        assert len(backups) == 1
        assert backups[0] != old_backup
        assert backups[0].read_bytes() == b"database updated"

    def test_backup_failure_does_not_open_database(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        access = MagicMock()
        with (
            patch(
                "comken.toolbox.access.handler.shutil.copy2", side_effect=PermissionError("拒否")
            ),
            patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access),
            pytest.raises(AccessError, match="更新を中止"),
        ):
            AccessDatabase(path, local_copy=False, backup=True, backup_dir=tmp_path / "backup")
        access.OpenCurrentDatabase.assert_not_called()

    def test_backup_folder_creation_failure_does_not_open_database(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        access = MagicMock()
        with (
            patch("comken.toolbox.access.handler.Path.mkdir", side_effect=PermissionError("拒否")),
            patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access),
            pytest.raises(AccessError, match=r"backup_dir.*ローカルフォルダ"),
        ):
            AccessDatabase(path, local_copy=False, backup=True)
        access.OpenCurrentDatabase.assert_not_called()

    def test_lock_file_warns_during_backup(self, tmp_path, caplog):
        path = tmp_path / "顧客.accdb"
        path.touch()
        path.with_suffix(".laccdb").touch()
        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            caplog.at_level(logging.WARNING, logger="comken.toolbox.access.handler"),
            AccessDatabase(path, local_copy=False, backup=True, backup_dir=tmp_path / "backup"),
        ):
            pass
        assert "他の利用者が Access を開いている状態" in caplog.text

    def test_dry_run_skips_backup(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()
        backup_folder = tmp_path / "backups"
        with (
            dry_run(),
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=False, backup=True, backup_dir=backup_folder),
        ):
            pass
        assert not backup_folder.exists()

    def test_default_backup_folder_is_next_to_database(self, monkeypatch, tmp_path):
        current_folder = tmp_path / "current"
        database_folder = tmp_path / "shared"
        current_folder.mkdir()
        database_folder.mkdir()
        monkeypatch.chdir(current_folder)
        path = database_folder / "顧客.accdb"
        path.write_bytes(b"database")

        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            AccessDatabase(path, local_copy=False, backup=True),
        ):
            pass

        backups = list((database_folder / "backup").glob("*.accdb"))
        assert len(backups) == 1
        assert not (current_folder / "backup").exists()

    def test_local_copy_logs_that_changes_are_not_reflected(self, tmp_path, caplog):
        path = tmp_path / "顧客.accdb"
        path.touch()

        with (
            patch(
                "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
            ),
            caplog.at_level(logging.INFO, logger="comken.toolbox.access.handler"),
            AccessDatabase(path, local_copy=True),
        ):
            pass

        assert "元のデータベースへの変更は反映されません" in caplog.text

    def test_copy_failure_raises_access_error(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.touch()

        with (
            patch(
                "comken.toolbox.access.handler.shutil.copy2", side_effect=PermissionError("使用中")
            ),
            pytest.raises(AccessError, match="読み取り権限"),
        ):
            AccessDatabase(path, local_copy=True)

    def test_run_macro_calls_do_cmd(self, tmp_path):
        database, access = _database(tmp_path)
        database.run_macro("日次整形")
        access.DoCmd.RunMacro.assert_called_once_with("日次整形")

    def test_run_function_calls_application_run(self, tmp_path):
        database, access = _database(tmp_path)
        database.run_function("集計", 1, "A")
        access.Run.assert_called_once_with("集計", 1, "A")

    def test_run_query_executes_saved_query_by_name(self, tmp_path):
        database, access = _database(tmp_path)
        _set_sources(access, [], ["Q_日次更新"])

        database.run_query("Q_日次更新")

        access.CurrentDb.return_value.QueryDefs.return_value.Execute.assert_called_once_with(128)

    def test_run_query_rejects_unknown_query(self, tmp_path):
        database, access = _database(tmp_path)
        _set_sources(access, [], ["Q_日次更新"])

        with pytest.raises(AccessError, match=r"Q_なし.*Q_日次更新"):
            database.run_query("Q_なし")

    def test_set_temp_vars_adds_each_item(self, tmp_path):
        database, access = _database(tmp_path)

        database.set_temp_vars({"開始日": "2026-10-01", "件数": 3, "比率": 1.5})

        assert [args.args for args in access.TempVars.Add.call_args_list] == [
            ("開始日", "2026-10-01"),
            ("件数", 3),
            ("比率", 1.5),
        ]

    def test_set_temp_vars_keeps_bool_as_bool(self, tmp_path):
        database, access = _database(tmp_path)

        database.set_temp_vars({"真": True, "偽": False})

        passed = [args.args[1] for args in access.TempVars.Add.call_args_list]
        assert passed == [True, False]
        # True が 1 になると Access 側で真偽値にならないため、型まで確かめる
        assert [type(value) for value in passed] == [bool, bool]

    def test_set_temp_vars_converts_date_but_keeps_datetime(self, tmp_path):
        database, access = _database(tmp_path)

        database.set_temp_vars({"日付": date(2026, 10, 1), "日時": _AFTERNOON})

        assert [args.args for args in access.TempVars.Add.call_args_list] == [
            ("日付", _DAY_START),
            ("日時", _AFTERNOON),
        ]

    def test_set_temp_vars_adds_again_for_the_same_name(self, tmp_path):
        database, access = _database(tmp_path)

        database.set_temp_vars({"開始日": date(2026, 10, 1)})
        database.set_temp_vars({"開始日": date(2026, 10, 2)})

        assert [args.args for args in access.TempVars.Add.call_args_list] == [
            ("開始日", _DAY_START),
            ("開始日", _NEXT_DAY_START),
        ]

    @pytest.mark.parametrize(
        "value",
        [None, [1], Decimal("1.5"), b"\x01"],
        ids=["none", "list", "decimal", "bytes"],
    )
    def test_set_temp_vars_rejects_values_access_cannot_hold(self, tmp_path, value):
        database, access = _database(tmp_path)

        with pytest.raises(AccessError, match="渡せない"):
            database.set_temp_vars({"開始日": value})

        access.TempVars.Add.assert_not_called()

    def test_set_temp_vars_sets_nothing_when_a_later_value_is_invalid(self, tmp_path):
        """途中の値が渡せないとき、手前の値だけが設定された状態にならない。"""
        database, access = _database(tmp_path)

        with pytest.raises(AccessError, match="渡せない"):
            database.set_temp_vars({"開始日": "2026-10-01", "終了日": None})  # type: ignore[dict-item]

        access.TempVars.Add.assert_not_called()

    def test_set_temp_vars_error_message_keeps_the_value_out(self, tmp_path):
        database, _ = _database(tmp_path)
        # 実行時に落とす値（静的型では TempVarValue に入らない）をわざと渡す
        values: dict[str, Any] = {"顧客名": ["山田太郎", "鈴木花子"]}

        with pytest.raises(AccessError) as error:
            database.set_temp_vars(values)

        assert "list" in str(error.value)
        assert "山田太郎" not in str(error.value)

    @pytest.mark.parametrize("name", ["", 1, None], ids=["empty", "int", "none"])
    def test_set_temp_vars_rejects_names_that_are_not_non_empty_str(self, tmp_path, name):
        database, access = _database(tmp_path)

        with pytest.raises(AccessError, match="名前"):
            database.set_temp_vars({name: 1})

        access.TempVars.Add.assert_not_called()

    def test_set_temp_vars_wraps_com_error_without_value(self, tmp_path, caplog):
        database, access = _database(tmp_path)
        access.TempVars.Add.side_effect = RuntimeError("COM の失敗")
        customer_name = "山田太郎"

        with (
            caplog.at_level(logging.DEBUG, logger="comken.toolbox.access.handler"),
            pytest.raises(AccessError) as error,
        ):
            database.set_temp_vars({"顧客名": customer_name})

        assert isinstance(error.value.__cause__, RuntimeError)
        assert "顧客名" in str(error.value)
        # 値は顧客情報になりうるので、例外メッセージにもログにも出さない
        assert customer_name not in str(error.value)
        assert customer_name not in caplog.text

    def test_clear_temp_vars_calls_remove_all(self, tmp_path):
        database, access = _database(tmp_path)

        database.clear_temp_vars()

        access.TempVars.RemoveAll.assert_called_once_with()

    def test_dry_run_still_sets_temp_vars(self, tmp_path):
        database, access = _database(tmp_path)

        with dry_run():
            database.set_temp_vars({"開始日": date(2026, 10, 1)})

        # セッション内の設定なので dry-run でも実行する（結果の検証手順が通常と同じになる）
        access.TempVars.Add.assert_called_once_with("開始日", _DAY_START)

    def test_export_csv_calls_transfer_text(self, tmp_path):
        database, access = _database(tmp_path)
        _set_sources(access, ["T_出力"])
        target = tmp_path / "out.csv"
        database.export_csv("T_出力", target, "cp932")
        access.DoCmd.TransferText.assert_called_once_with(
            2, "", "T_出力", str(target.resolve()), True, "", 932
        )

    def test_rows_is_generator_and_reads_batches(self, tmp_path):
        database, access = _database(tmp_path)
        _set_sources(access, ["T_出力"])
        recordset = access.CurrentDb.return_value.OpenRecordset.return_value
        recordset.Fields.Count = 2
        recordset.Fields.Item.side_effect = [MagicMock(Name="ID"), MagicMock(Name="名前")]
        recordset.EOF = False
        recordset.GetRows.side_effect = [((1, 2), ("A", "B")), ()]
        rows = database.iter_rows("T_出力")
        assert inspect.isgenerator(rows)
        assert list(rows) == [{"ID": 1, "名前": "A"}, {"ID": 2, "名前": "B"}]
        recordset.GetRows.assert_called_with(1000)
        recordset.Close.assert_called_once()

    def test_read_table_warns_when_rows_exceed_threshold(self, tmp_path, monkeypatch, caplog):
        database, access = _database(tmp_path)
        _set_sources(access, ["T_出力"])
        recordset = access.CurrentDb.return_value.OpenRecordset.return_value
        recordset.Fields.Count = 1
        recordset.Fields.Item.return_value = MagicMock(Name="ID")
        monkeypatch.setattr("comken.toolbox.access.handler._LARGE_TABLE_WARNING_THRESHOLD", 10)

        def fake_iter_rows(self, source):
            for index in range(20):
                yield {"ID": index}

        monkeypatch.setattr(AccessDatabase, "iter_rows", fake_iter_rows)

        with caplog.at_level(logging.WARNING, logger="comken.toolbox.access.handler"):
            result = database.read_table("T_出力")

        assert len(result) == 20
        assert "AccessDatabase.read_table" in caplog.text
        assert "20 行" in caplog.text
        assert "iter_rows()" in caplog.text

    def test_read_table_does_not_warn_below_threshold(self, tmp_path, monkeypatch, caplog):
        database, access = _database(tmp_path)
        _set_sources(access, ["T_出力"])
        recordset = access.CurrentDb.return_value.OpenRecordset.return_value
        recordset.Fields.Count = 1
        recordset.Fields.Item.return_value = MagicMock(Name="ID")
        monkeypatch.setattr("comken.toolbox.access.handler._LARGE_TABLE_WARNING_THRESHOLD", 10)

        def fake_iter_rows(self, source):
            for index in range(5):
                yield {"ID": index}

        monkeypatch.setattr(AccessDatabase, "iter_rows", fake_iter_rows)

        with caplog.at_level(logging.WARNING, logger="comken.toolbox.access.handler"):
            result = database.read_table("T_出力")

        assert len(result) == 5
        assert "大量データは" not in caplog.text

    def test_missing_source_lists_existing_names(self, tmp_path):
        database, access = _database(tmp_path)
        _set_sources(access, ["T_顧客"], ["Q_出力"])
        with pytest.raises(AccessError, match=r"T_顧客.*Q_出力"):
            database.export_csv("T_なし", tmp_path / "out.csv")

    def test_dry_run_skips_external_operations(self, tmp_path):
        database, access = _database(tmp_path)
        _set_sources(access, ["T_出力"], ["Q_更新"])
        with dry_run():
            database.run_macro("日次整形")
            database.run_function("集計")
            database.run_query("Q_更新")
            database.export_csv("T_出力", tmp_path / "out.csv")
        access.DoCmd.RunMacro.assert_not_called()
        access.Run.assert_not_called()
        access.CurrentDb.return_value.QueryDefs.assert_not_called()
        access.DoCmd.TransferText.assert_not_called()

    def test_context_manager_quits_after_exception(self, tmp_path):
        database, access = _database(tmp_path)
        with pytest.raises(RuntimeError), database:
            raise RuntimeError("test")
        access.Quit.assert_called_once()

    @pytest.mark.parametrize("suffix", [".xlsx", ".csv"])
    def test_unsupported_suffix(self, tmp_path, suffix):
        with pytest.raises(UnsupportedFileSuffixError):
            AccessDatabase(tmp_path / f"data{suffix}")


class TestAccessLocalCopyCleanup:
    def test_local_copy_of_read_only_source_is_writable(self, tmp_path):
        """読み取り専用の元を写したローカルコピーは、後から消せるようにする。"""
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        path.chmod(stat.S_IREAD)
        access = MagicMock()
        opened_path = None

        try:
            with (
                patch(
                    "comken.toolbox.access.handler.win32com.client.DispatchEx",
                    return_value=access,
                ),
                AccessDatabase(path, local_copy=True),
            ):
                opened_path = Path(access.OpenCurrentDatabase.call_args.args[0])
                assert opened_path.stat().st_mode & stat.S_IWRITE
        finally:
            path.chmod(stat.S_IWRITE)
            if opened_path is not None and opened_path.exists():
                # 検証後に残さない（読み取り専用だと消せないため）
                opened_path.chmod(stat.S_IWRITE)
                opened_path.unlink(missing_ok=True)

    def test_waits_until_access_releases_local_copy(self, tmp_path):
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        access = MagicMock()
        _hold_open_on_quit(access, release_after_seconds=1.0)

        with (
            patch("comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=access),
            AccessDatabase(path, local_copy=True),
        ):
            local_copy_folder = Path(access.OpenCurrentDatabase.call_args.args[0]).parent

        assert not local_copy_folder.exists()

    def test_warns_without_raising_when_local_copy_stays_locked(
        self, tmp_path, monkeypatch, caplog
    ):
        monkeypatch.setattr("comken.core.files.ops.LOCAL_COPY_RELEASE_TIMEOUT_SECONDS", 0.5)
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")
        access = MagicMock()
        _hold_open_on_quit(access, release_after_seconds=None)

        try:
            with (
                patch(
                    "comken.toolbox.access.handler.win32com.client.DispatchEx",
                    return_value=access,
                ),
                caplog.at_level(logging.WARNING, logger="comken.core.files.ops"),
                AccessDatabase(path, local_copy=True),
            ):
                pass
        finally:
            access.held_handle.close()

        assert "ローカルコピーを削除できませんでした" in caplog.text

    def test_removes_stale_local_copies_from_earlier_runs(self, tmp_path, temp_folder):
        stale_folder = temp_folder / f"{access_handler.LOCAL_COPY_FOLDER_PREFIX}old"
        stale_folder.mkdir()
        (stale_folder / "database.accdb").write_bytes(b"old")
        set_created_seconds_ago(stale_folder, ops.STALE_LOCAL_COPY_SECONDS + 60)
        # 同時に動いている別の実行のコピーは新しいので残す
        running_folder = temp_folder / f"{access_handler.LOCAL_COPY_FOLDER_PREFIX}running"
        running_folder.mkdir()
        path = tmp_path / "顧客.accdb"
        path.write_bytes(b"database")

        with patch(
            "comken.toolbox.access.handler.win32com.client.DispatchEx", return_value=MagicMock()
        ):
            AccessDatabase(path, local_copy=True)._close()

        assert not stale_folder.exists()
        assert running_folder.exists()
