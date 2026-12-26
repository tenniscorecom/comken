"""新しい環境別・ローカルログ設定のテスト。"""

import importlib
import logging
import os
import socket
import sys
import sysconfig
from datetime import date
from pathlib import Path

import pytest

from comken.core import logger
from comken.core.logger import Backoffice, Intranet, setup_local_logging, setup_logging
from comken.core.logger.environment import (
    CONSOLE_HANDLER_NAME,
    ENVIRONMENT_HANDLER_NAME,
    ETC_FOLDER_NAME,
    LOCAL_HANDLER_NAME,
    _format_external_handlers,
    external_debug_filter,
)
from comken.core.logger.environment import (
    setup_logging as environment_setup_logging,
)
from comken.core.logger.site import LoggerSite
from comken.exceptions import (
    LoggingAlreadyConfiguredError,
    LoggingConflictError,
    LogRootNotConfiguredError,
    SiteOwnerRequiredError,
)
from comken.runtime import dry_run
from tests.state_reset import reset_version_log

local_module = importlib.import_module("comken.core.logger.local")


class _LogCapture(logging.Handler):
    """テスト用に root ログをメモリへ捕捉するハンドラー。"""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def isolated_logging():
    """root logger の設定をテスト間で分離する。"""
    root_logger = logging.getLogger()
    original_handlers = root_logger.handlers[:]
    original_level = root_logger.level
    root_logger.handlers.clear()
    try:
        yield root_logger
    finally:
        for handler in root_logger.handlers[:]:
            root_logger.removeHandler(handler)
            handler.close()
        root_logger.handlers.extend(original_handlers)
        root_logger.setLevel(original_level)


@pytest.fixture(autouse=True)
def _reset_version_log_flag():
    """バージョン記録のフラグをテストごとにリセットする。

    ``isolated_logging`` は root logger の handler だけを片付け、 モジュール側の
    ``_version_logged`` は触らない。 フラグが残っていると、別テストの
    「最初の呼び出しでバージョンが出る」検証が通らないため autouse で必ず破棄する。
    """
    reset_version_log()
    try:
        yield
    finally:
        reset_version_log()


def _prepare_site(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    folder_name: str = "test-folder",
) -> Path:
    """LOG_ROOT と LOG_FOLDER_NAMES を一時ディレクトリへ向ける。"""
    logging.getLogger().handlers.clear()
    hostname = socket.gethostname().lower()
    for site in (Backoffice, Intranet):
        monkeypatch.setattr(site, "LOG_ROOT", str(tmp_path))
        monkeypatch.setattr(site, "LOG_FOLDER_NAMES", {hostname: folder_name})
    monkeypatch.setattr("comken.core.logger.environment.today", lambda: date(2026, 8, 21))
    return tmp_path / folder_name


class TestSetup:
    def test_package_exports_implementation_directly(self):
        assert logger.setup_logging is environment_setup_logging

    def test_backoffice_adds_root_handlers(self, isolated_logging, tmp_path, monkeypatch):
        log_dir = _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        assert len(isolated_logging.handlers) == 2
        assert {handler.name for handler in isolated_logging.handlers} == {
            CONSOLE_HANDLER_NAME,
            ENVIRONMENT_HANDLER_NAME,
        }
        assert (log_dir / "backoffice-2026-08-21.log").exists()

    def test_intranet_uses_its_name(self, isolated_logging, tmp_path, monkeypatch):
        log_dir = _prepare_site(monkeypatch, tmp_path)
        setup_logging(Intranet)
        assert (log_dir / "intranet-2026-08-21.log").exists()

    def test_second_call_raises(self, isolated_logging, tmp_path, monkeypatch):
        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_logging(Backoffice)

    def test_existing_handler_raises(self, isolated_logging):
        isolated_logging.handlers.clear()
        isolated_logging.addHandler(logging.StreamHandler())
        with pytest.raises(LoggingConflictError):
            setup_logging(Backoffice)

    def test_missing_owner_raises(self, isolated_logging):
        isolated_logging.handlers.clear()

        class OwnerMissing(LoggerSite):
            NAME = "missing"

        with pytest.raises(SiteOwnerRequiredError):
            setup_logging(OwnerMissing)

    def test_missing_log_root_raises_before_creating_files(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """LOG_ROOT が空のときは、ファイルを作る前に例外で止まる。"""
        logging.getLogger().handlers.clear()
        monkeypatch.setattr(Backoffice, "LOG_ROOT", "")
        monkeypatch.setattr(
            Backoffice,
            "LOG_FOLDER_NAMES",
            {socket.gethostname().lower(): "test-folder"},
        )

        with pytest.raises(LogRootNotConfiguredError):
            setup_logging(Backoffice)

        # 空フォルダすら作られていないことを確認（運用側に空フォルダを残さない）。
        assert list(tmp_path.iterdir()) == []

    def test_output_includes_process_id(self, isolated_logging, tmp_path, monkeypatch):
        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        logging.getLogger("sample").info("done")
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.FileHandler)
        )
        file_handler.flush()
        text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
        assert f"[pid={os.getpid()}]" in text

    def test_hostname_lookup_is_case_insensitive(self, isolated_logging, tmp_path, monkeypatch):
        """LOG_FOLDER_NAMES のキーと取得側ホスト名の大小が違っても照合される。"""
        logging.getLogger().handlers.clear()
        mixed_case = "MixedCase-Host-01"
        # 取得側は mixed case（大小が混在）として固定する。
        monkeypatch.setattr(
            "comken.core.logger.environment.socket.gethostname",
            lambda: mixed_case,
        )
        # 登録側はわざと違うケース（upper）で書く。
        monkeypatch.setattr(Backoffice, "LOG_ROOT", str(tmp_path))
        monkeypatch.setattr(
            Backoffice,
            "LOG_FOLDER_NAMES",
            {mixed_case.upper(): "test-folder"},
        )
        monkeypatch.setattr("comken.core.logger.environment.today", lambda: date(2026, 8, 21))

        setup_logging(Backoffice)

        assert (tmp_path / "test-folder" / "backoffice-2026-08-21.log").exists()

    def test_unregistered_host_falls_back_to_etc(self, isolated_logging, tmp_path, monkeypatch):
        """LOG_FOLDER_NAMES に存在しない端末では LOG_ROOT/_etc/etc_{ホスト名}/ へ書かれる。"""
        _prepare_site(monkeypatch, tmp_path, folder_name="real-folder")
        # 登録側のキーを実際のホスト名（小文字）と別の文字列へ差し替え。
        monkeypatch.setattr(Backoffice, "LOG_FOLDER_NAMES", {"no-such-host": "real-folder"})
        hostname = socket.gethostname().lower()

        setup_logging(Backoffice)

        etc_subdir = tmp_path / ETC_FOLDER_NAME / f"etc_{hostname}"
        assert (etc_subdir / "backoffice-2026-08-21.log").exists()
        # 登録したフォルダには書かれない。
        assert not (tmp_path / "real-folder").exists()

    def test_value_with_path_separator_falls_back_to_etc(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """LOG_FOLDER_NAMES の値にパス区切りが含まれている場合は未登録として扱う。

        ``Path(LOG_ROOT) / value`` の ``/`` 演算子は、value が絶対パスのときに
        ``LOG_ROOT`` を捨てて value 側へ書き込む罠がある。未登録扱いにすることで、
        LOG_ROOT 配下にだけ書かれることを保証する。
        """
        _prepare_site(monkeypatch, tmp_path, folder_name="normal-folder")
        hostname = socket.gethostname().lower()
        # 絶対パスが書かれていたケース（Windows 形式）。
        monkeypatch.setattr(
            Backoffice,
            "LOG_FOLDER_NAMES",
            {hostname: r"C:\wrong\place"},
        )
        setup_logging(Backoffice)
        # 通常フォルダと C:\wrong\place は作らず、_etc/etc_{hostname}/ に書かれる。
        assert not (tmp_path / "normal-folder").exists()
        etc_subdir = tmp_path / ETC_FOLDER_NAME / f"etc_{hostname}"
        assert (etc_subdir / "backoffice-2026-08-21.log").exists()

    def test_unregistered_host_and_invalid_value_write_to_separate_hostname_folders(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """未登録ホストと値が不正なホストが両方起きても、両方とも自分の
        ホスト名のフォルダ（``etc_{ホスト名}/``）に書かれる。

        旧実装は ``LOG_ROOT/_etc_`` 1 か所にまとめていたので、未登録と不正値の
        両方が起きるとどの端末のログか区別できなかった。今回の 2 階層仕様では
        ``_etc/etc_{ホスト名}/`` で分かれるため、どちらのケースも実ホスト名
        ベースのサブフォルダに書かれることを確認する。

        ``setup_logging()`` は 1 プロセスで 1 回しか安全に呼べない設計
        （``LoggingAlreadyConfiguredError``）なので、同一プロセス内で複数ホスト
        を再現する必要はない。「フォルダ名が固定の ``_etc_`` ではなく、毎回
        実ホスト名（``etc_{hostname}``）になっている」ことを両ケースで
        確認する形に留める。
        """
        hostname = socket.gethostname().lower()

        # ケース1: 未登録ホスト（登録側のキーに実ホスト名が含まれない）。
        _prepare_site(monkeypatch, tmp_path, folder_name="real-folder")
        monkeypatch.setattr(Backoffice, "LOG_FOLDER_NAMES", {"no-such-host": "real-folder"})
        setup_logging(Backoffice)
        unregistered_path = (
            tmp_path / ETC_FOLDER_NAME / f"etc_{hostname}" / "backoffice-2026-08-21.log"
        )

        # ケース2: 値がパス区切りを含むホスト（実ホスト名キーで絶対パス値が書かれている）。
        # 1 回目の setup_logging() が root に handler を残しているので、
        # 2 回目を呼べるようにクリアしてから再度 ``_prepare_site`` する。
        for handler in logging.getLogger().handlers[:]:
            logging.getLogger().removeHandler(handler)
            handler.close()
        _prepare_site(monkeypatch, tmp_path, folder_name="normal-folder")
        monkeypatch.setattr(
            Backoffice,
            "LOG_FOLDER_NAMES",
            {hostname: r"C:\wrong\place"},
        )
        setup_logging(Backoffice)
        invalid_path = tmp_path / ETC_FOLDER_NAME / f"etc_{hostname}" / "backoffice-2026-08-21.log"

        # 両方のケースで etc_{ホスト名}/ フォルダが使われ、ログファイルが
        # それぞれ同じホスト名のサブフォルダ内に書かれている。
        # 旧実装なら ``_etc_/backoffice-2026-08-21.log`` （固定）だった。
        assert unregistered_path.exists()
        assert invalid_path.exists()
        # 両ケースとも、登録フォルダにも ``C:\wrong\place`` にも書かれない。
        assert not (tmp_path / "real-folder").exists()
        assert not (tmp_path / "normal-folder").exists()

    def test_writes_japanese_as_utf8(self, isolated_logging, tmp_path, monkeypatch):
        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        logging.getLogger("sample").info("処理が完了しました")
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.FileHandler)
        )
        file_handler.flush()
        assert "処理が完了しました" in Path(file_handler.baseFilename).read_text(encoding="utf-8")

    def test_setup_logging_writes_version_to_log_file(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """``setup_logging()`` のあとに ``comken v{__version__}`` が 1 行出ている。"""
        from comken import __version__

        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if handler.name == ENVIRONMENT_HANDLER_NAME
        )
        file_handler.flush()
        text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
        assert f"comken v{__version__}" in text

    def test_setup_logging_writes_version_only_once(self, isolated_logging, tmp_path, monkeypatch):
        """``setup_logging()`` を 2 回呼ぼうとしても、1 回目は通って 2 回目は
        ``LoggingAlreadyConfiguredError`` で止まる。 バージョン記録は 1 回しか出ない。"""
        from comken import __version__

        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_logging(Backoffice)
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if handler.name == ENVIRONMENT_HANDLER_NAME
        )
        file_handler.flush()
        text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
        assert text.count(f"comken v{__version__}") == 1


class TestLocal:
    def test_package_exports_implementation_directly(self):
        assert logger.setup_local_logging is local_module.setup_local_logging

    def _prepare(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        logging.getLogger().handlers.clear()
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))

    def test_default_path(self, isolated_logging, tmp_path, monkeypatch):
        self._prepare(monkeypatch, tmp_path)
        setup_local_logging()
        assert (tmp_path / "logs" / "local-2026-08-21.log").exists()
        assert {handler.name for handler in isolated_logging.handlers} == {
            CONSOLE_HANDLER_NAME,
            LOCAL_HANDLER_NAME,
        }

    def test_console_level_can_be_debug(self, isolated_logging, tmp_path, monkeypatch):
        self._prepare(monkeypatch, tmp_path)
        result = setup_local_logging(console_level=logging.DEBUG)
        stream_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, logging.FileHandler)
        )
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.FileHandler)
        )
        assert result is None
        assert stream_handler.level == logging.DEBUG
        assert file_handler.level == logging.INFO

    def test_file_level_can_be_debug(self, isolated_logging, tmp_path, monkeypatch):
        self._prepare(monkeypatch, tmp_path)
        setup_local_logging(file_level=logging.DEBUG)
        stream_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, logging.FileHandler)
        )
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.FileHandler)
        )
        assert stream_handler.level == logging.INFO
        assert file_handler.level == logging.DEBUG

    def test_levels_default_to_debug_inside_debug_block(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """``with debug():`` の中で呼ぶと、両レベルとも既定で DEBUG になる。"""
        from comken.runtime import debug

        self._prepare(monkeypatch, tmp_path)
        with debug():
            setup_local_logging()
        stream_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, logging.FileHandler)
        )
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.FileHandler)
        )
        assert stream_handler.level == logging.DEBUG
        assert file_handler.level == logging.DEBUG

    def test_explicit_level_overrides_debug_block(self, isolated_logging, tmp_path, monkeypatch):
        """明示的に渡した ``console_level`` / ``file_level`` は ``debug()`` より優先する。"""
        from comken.runtime import debug

        self._prepare(monkeypatch, tmp_path)
        with debug():
            setup_local_logging(console_level=logging.WARNING, file_level=logging.ERROR)
        stream_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, logging.FileHandler)
        )
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.FileHandler)
        )
        assert stream_handler.level == logging.WARNING
        assert file_handler.level == logging.ERROR

    def test_custom_path(self, isolated_logging, tmp_path, monkeypatch):
        self._prepare(monkeypatch, tmp_path)
        custom_path = tmp_path / "custom" / "logs"
        setup_local_logging(path=custom_path)
        assert (custom_path / "local-2026-08-21.log").exists()

    def test_dry_run_entered_before_setup_is_logged_to_file(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """ログの準備の前に dry-run に入っても、「dry-run で動かしています」がファイルに 1 行残る。

        ``with debug(False), dry_run():`` と 1 行で入ってから準備する書き方のため。
        """
        self._prepare(monkeypatch, tmp_path)
        with dry_run():
            setup_local_logging()
            with dry_run():  # 中で入り直しても増えない
                pass

        text = (tmp_path / "logs" / "local-2026-08-21.log").read_text(encoding="utf-8")
        assert text.count("dry-run で動かしています") == 1

    def test_dry_run_left_before_setup_is_not_logged(self, isolated_logging, tmp_path, monkeypatch):
        """準備の前に dry-run を抜けていたら、あとの準備で知らせを出さない（もう dry-run でない）。

        ここで出すと、本番で動いたログに「dry-run で動かしています」が残り、見誤る。
        """
        self._prepare(monkeypatch, tmp_path)
        with dry_run():
            pass
        setup_local_logging()

        text = (tmp_path / "logs" / "local-2026-08-21.log").read_text(encoding="utf-8")
        assert "dry-run で動かしています" not in text

    def test_dry_run_notice_once_with_both_setups(self, isolated_logging, tmp_path, monkeypatch):
        """基盤のログと手元のログの両方を準備しても、知らせは 1 回だけ（基盤のログに残る）。"""
        _prepare_site(monkeypatch, tmp_path)
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))
        with dry_run():
            setup_logging(Backoffice)
            setup_local_logging(path=tmp_path / "local")

        for handler in isolated_logging.handlers:
            handler.flush()
        counts = [
            path.read_text(encoding="utf-8").count("dry-run で動かしています")
            for path in sorted(tmp_path.rglob("*.log"))
        ]
        assert sorted(counts) == [0, 1]

    def test_relative_path_uses_project_dir(self, isolated_logging, tmp_path, monkeypatch):
        self._prepare(monkeypatch, tmp_path)
        setup_local_logging(path="custom-logs")
        assert (tmp_path / "custom-logs" / "local-2026-08-21.log").exists()

    def test_after_setup_reuses_console(self, isolated_logging, tmp_path, monkeypatch):
        log_dir = _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        console_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, logging.FileHandler)
        )

        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))
        setup_local_logging(console_level=logging.DEBUG, file_level=logging.WARNING)

        assert len(isolated_logging.handlers) == 3
        assert isolated_logging.handlers.count(console_handler) == 1
        assert {handler.name for handler in isolated_logging.handlers} == {
            CONSOLE_HANDLER_NAME,
            ENVIRONMENT_HANDLER_NAME,
            LOCAL_HANDLER_NAME,
        }
        assert console_handler.level == logging.DEBUG
        assert isolated_logging.level == logging.DEBUG
        assert (log_dir / "backoffice-2026-08-21.log").exists()

    def test_local_then_setup_reuses_console(self, isolated_logging, tmp_path, monkeypatch):
        """setup_local_logging() → setup_logging() の順でも動き、console は二重にならない。"""
        _prepare_site(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))

        setup_local_logging(console_level=logging.DEBUG, file_level=logging.WARNING)
        setup_logging(Backoffice)

        assert {handler.name for handler in isolated_logging.handlers} == {
            CONSOLE_HANDLER_NAME,
            ENVIRONMENT_HANDLER_NAME,
            LOCAL_HANDLER_NAME,
        }
        console_handler = next(
            h for h in isolated_logging.handlers if h.name == CONSOLE_HANDLER_NAME
        )
        environment_handler = next(
            h for h in isolated_logging.handlers if h.name == ENVIRONMENT_HANDLER_NAME
        )
        local_handler = next(h for h in isolated_logging.handlers if h.name == LOCAL_HANDLER_NAME)
        # setup_local_logging() が決めた console_level を setup_logging() が上書きしない。
        assert console_handler.level == logging.DEBUG
        assert environment_handler.level == logging.INFO
        assert local_handler.level == logging.WARNING

    def test_setup_then_local_then_setup_raises(self, isolated_logging, tmp_path, monkeypatch):
        """setup_logging() → setup_local_logging() → setup_logging() の順は
        3 つ目を足す操作なので例外。"""
        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))
        setup_local_logging()

        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_logging(Backoffice)

    def test_setup_then_local_then_local_raises(self, isolated_logging, tmp_path, monkeypatch):
        """setup_logging() → setup_local_logging() → setup_local_logging() の順も
        3 つ目を足す操作なので例外。"""
        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))
        setup_local_logging()

        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_local_logging()

    def test_unknown_handler_configuration_raises(self, isolated_logging):
        console_handler = logging.StreamHandler()
        console_handler.set_name("comken.console")
        unknown_file_handler = logging.FileHandler(os.devnull, encoding="utf-8")
        unknown_file_handler.set_name("unknown")
        isolated_logging.addHandler(console_handler)
        isolated_logging.addHandler(unknown_file_handler)

        try:
            with pytest.raises(LoggingConflictError):
                setup_local_logging()
        finally:
            isolated_logging.removeHandler(unknown_file_handler)
            unknown_file_handler.close()

    def test_external_handler_raises_at_setup_logging(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """外部ハンドラーが混ざっている状態で setup_logging() を呼ぶと例外。"""
        _prepare_site(monkeypatch, tmp_path)
        external = logging.StreamHandler()
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError):
                setup_logging(Backoffice)
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_second_call_raises(self, isolated_logging, tmp_path, monkeypatch):
        self._prepare(monkeypatch, tmp_path)
        setup_local_logging()
        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_local_logging()

    def test_external_handler_raises_at_setup_local_logging(self, isolated_logging):
        isolated_logging.addHandler(logging.StreamHandler())
        try:
            with pytest.raises(LoggingConflictError):
                setup_local_logging()
        finally:
            for h in isolated_logging.handlers[:]:
                isolated_logging.removeHandler(h)
                h.close()

    def test_output_includes_process_id(self, isolated_logging, tmp_path, monkeypatch):
        self._prepare(monkeypatch, tmp_path)
        setup_local_logging()
        module_logger = logging.getLogger("sample.module")
        module_logger.info("done")
        file_handler = next(
            handler
            for handler in isolated_logging.handlers
            if isinstance(handler, logging.FileHandler)
        )
        file_handler.flush()
        text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
        assert f"[pid={os.getpid()}]" in text
        assert "sample.module: done" in text

    def test_root_level_is_min_of_own_handlers_alone(self, isolated_logging, tmp_path, monkeypatch):
        """setup_local_logging() 単独呼び出しで root level は INFO
        （=自分の handler の min）になる。"""
        self._prepare(monkeypatch, tmp_path)
        setup_local_logging()
        assert isolated_logging.level == logging.INFO

    def test_root_level_uses_lower_of_console_and_file(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """console_level と file_level が異なるとき、root は低い方になる。"""
        self._prepare(monkeypatch, tmp_path)
        setup_local_logging(console_level=logging.WARNING, file_level=logging.DEBUG)
        assert isolated_logging.level == logging.DEBUG

        self._prepare(monkeypatch, tmp_path)
        setup_local_logging(console_level=logging.DEBUG, file_level=logging.WARNING)
        assert isolated_logging.level == logging.DEBUG

    def test_root_level_after_setup_and_local_is_min_of_three(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """setup_logging() と setup_local_logging() が両方走った後は
        console / environment / local の min。"""
        _prepare_site(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))

        setup_local_logging(console_level=logging.DEBUG, file_level=logging.WARNING)
        setup_logging(Backoffice)

        # INFO (env), DEBUG (console), WARNING (local) → DEBUG
        assert isolated_logging.level == logging.DEBUG

    def test_external_notset_handler_does_not_make_root_notset(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """外部の NOTSET ハンドラーが root に追加されても root は NOTSET にならない。

        修正前は root_logger.handlers 全体から min() を取るため、外部の
        NOTSET(0) ハンドラーが混ざると root が NOTSET に巻き戻され、
        isEnabledFor() が DEBUG まで通す穴になっていた。

        ここでは setup_local_logging() 内で local_file_handler が root に追加された直後に
        外部 NOTSET ハンドラーが追加される状況を monkey-patch で再現する
        （実際の経路: setup 後に import 副作用でハンドラーが足される等）。
        """
        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)

        external_handler = logging.StreamHandler()
        # logging.StreamHandler のデフォルト level は NOTSET(0)。
        assert external_handler.level == logging.NOTSET

        real_add_handler = isolated_logging.addHandler

        def patched_add_handler(handler: logging.Handler) -> None:
            real_add_handler(handler)
            if handler.name == local_module.LOCAL_HANDLER_NAME:
                real_add_handler(external_handler)

        monkeypatch.setattr(isolated_logging, "addHandler", patched_add_handler)

        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))
        setup_local_logging()

        # 外部ハンドラーが root に付いていることを確認（テスト自体が穴を再現できているか）。
        assert external_handler in isolated_logging.handlers
        # 修正前は NOTSET になっていた。修正後は自分の handler の低い方 (INFO) になる。
        assert isolated_logging.level != logging.NOTSET
        assert isolated_logging.level == logging.INFO

    def test_setup_local_logging_writes_version_to_log_file(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """``setup_local_logging()`` のあとに ``comken v{__version__}`` が 1 行出ている。

        config.ini を使わない利用側（Salesforce レポートダウンローダー等）でも
        バージョンを残せるのが本来の要件。 ``setup_logging()`` と挙動を
        揃えるため、両関数で同じヘルパー（``log_version_once``）を呼ぶ。
        """
        from comken import __version__

        self._prepare(monkeypatch, tmp_path)
        setup_local_logging()
        file_handler = next(
            handler for handler in isolated_logging.handlers if handler.name == LOCAL_HANDLER_NAME
        )
        file_handler.flush()
        text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
        assert f"comken v{__version__}" in text

    def test_setup_local_logging_writes_version_only_once(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """``setup_local_logging()`` を 2 回呼ぼうとしても、1 回目は通って 2 回目は
        ``LoggingAlreadyConfiguredError`` で止まる。 バージョン記録は 1 回しか出ない。"""
        from comken import __version__

        self._prepare(monkeypatch, tmp_path)
        setup_local_logging()
        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_local_logging()
        file_handler = next(
            handler for handler in isolated_logging.handlers if handler.name == LOCAL_HANDLER_NAME
        )
        file_handler.flush()
        text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
        assert text.count(f"comken v{__version__}") == 1

    def test_version_logged_once_across_both_calls(self, isolated_logging, tmp_path, monkeypatch):
        """``setup_local_logging()`` と ``setup_logging()`` の両方を呼んでも、
        バージョン記録はファイルごとに 1 行ずつではなく、プロセス全体で 1 回。

        ``_version_logged`` を ``log_version_once`` の側で持つことで、
        どちらの関数から先に呼んでも 2 行に膨らまないことを担保する
        （ローカルファイルと環境ファイルでそれぞれ 1 行だと、 バージョン調査
        のたびに「同じ行が 2 か所にある」状態になって見落としやすい）。

        ファイルパスは ``_prepare_site`` のデフォルト（``test-folder``）と
        別名（``other-folder``）で分け、 フェーズ間で出力先が衝突しないよう
        にする。 ``comken.core.logger.environment.today`` も両フェーズで
        同じ日付に固定してファイル名を再現可能にしている。
        """
        from comken import __version__

        # フェーズ1: setup_logging() が先、 出力先フォルダは ``test-folder``
        _prepare_site(monkeypatch, tmp_path, folder_name="test-folder")
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))

        setup_logging(Backoffice)
        setup_local_logging()
        env_file = next(h for h in isolated_logging.handlers if h.name == ENVIRONMENT_HANDLER_NAME)
        local_file = next(h for h in isolated_logging.handlers if h.name == LOCAL_HANDLER_NAME)
        env_file.flush()
        local_file.flush()
        env_text = Path(env_file.baseFilename).read_text(encoding="utf-8")
        local_text = Path(local_file.baseFilename).read_text(encoding="utf-8")
        assert env_text.count(f"comken v{__version__}") == 1
        # setup_logging() 側で出たので、setup_local_logging() 側のファイルには出ない
        assert local_text.count(f"comken v{__version__}") == 0

        # フェーズ2: setup_local_logging() が先、 出力先フォルダは ``other-folder``
        # にして env ファイルパスが衝突しないようにする。
        for handler in isolated_logging.handlers[:]:
            isolated_logging.removeHandler(handler)
            handler.close()
        reset_version_log()
        _prepare_site(monkeypatch, tmp_path, folder_name="other-folder")
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))

        setup_local_logging()
        setup_logging(Backoffice)
        env_file = next(h for h in isolated_logging.handlers if h.name == ENVIRONMENT_HANDLER_NAME)
        local_file = next(h for h in isolated_logging.handlers if h.name == LOCAL_HANDLER_NAME)
        env_file.flush()
        local_file.flush()
        env_text = Path(env_file.baseFilename).read_text(encoding="utf-8")
        local_text = Path(local_file.baseFilename).read_text(encoding="utf-8")
        # setup_local_logging() 側で出たので、setup_logging() 側のファイルには出ない
        assert env_text.count(f"comken v{__version__}") == 0
        assert local_text.count(f"comken v{__version__}") == 1

    def test_version_not_logged_when_setup_raises(self, monkeypatch):
        """``setup_local_logging()`` が途中で例外で抜けたときは、バージョン記録が出ない。

        出力先が確保できない段階で出すと、その行は捨てられ、 フラグだけ立っ
        てしまう。 あとで ``setup_*`` を呼んでもフラグのせいで出ないため、
        例外で抜けた場合は出さない形にする。

        モジュール ``comken.core.logger.environment`` を介して参照しないと、
        ``global`` で書き換えた ``_version_logged`` がテスト側に反映されない
        （``from X import Y`` の参照は imut 時に固定される）。
        """
        import comken.core.logger.environment as environment_module

        # guard_root_handlers で LoggingConflictError を出すため、
        # 既に comken 以外の handler を root に乗せた状態を作る。
        existing = logging.StreamHandler()
        existing.set_name("external.library")
        logging.getLogger().addHandler(existing)
        try:
            with pytest.raises(LoggingConflictError):
                setup_local_logging()
            # 例外で抜けたので、 フラグは立っていない。
            assert environment_module._version_logged is False
            # フラグを直接 True にしてから ``log_version_once`` を呼ぶと、
            # 今度は 1 行出力されフラグが True のままになる（逆確認）。
            environment_module.log_version_once()
            assert environment_module._version_logged is True
        finally:
            logging.getLogger().removeHandler(existing)
            existing.close()


class TestOwner:
    """LoggerSite.OWNER が comken 共通の規約に従うことのテスト。"""

    def test_backoffice_owner_is_comken(self):
        assert Backoffice.OWNER == "comken"

    def test_intranet_owner_is_comken(self):
        assert Intranet.OWNER == "comken"


class TestLoggingConflict:
    """他ライブラリの handler が root に混ざっているときの振る舞い。"""

    def test_setup_raises_logging_conflict_with_external_handler(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """外部ハンドラーがある状態で setup_logging() を呼ぶと LoggingConflictError。"""
        _prepare_site(monkeypatch, tmp_path)
        external = logging.StreamHandler()
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError):
                setup_logging(Backoffice)
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_conflict_message_contains_handler_class_name(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """例外メッセージに既存ハンドラーのクラス名が含まれる。"""
        _prepare_site(monkeypatch, tmp_path)
        external = logging.StreamHandler()
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError) as excinfo:
                setup_logging(Backoffice)
            assert "StreamHandler" in str(excinfo.value)
            assert "external.library" in str(excinfo.value)
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_conflict_message_contains_filehandler_path(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """FileHandler が混ざっている場合、出力先のパスがメッセージに含まれる。"""
        _prepare_site(monkeypatch, tmp_path)
        external_path = tmp_path / "external.log"
        external = logging.FileHandler(external_path, encoding="utf-8")
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError) as excinfo:
                setup_logging(Backoffice)
            assert "FileHandler" in str(excinfo.value)
            assert str(external_path) in str(excinfo.value)
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_local_raises_logging_conflict_with_external_handler(self, isolated_logging):
        """外部ハンドラーがある状態で setup_local_logging() を呼んでも LoggingConflictError。"""
        external = logging.StreamHandler()
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError):
                setup_local_logging()
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_local_conflict_message_contains_handler_info(self, isolated_logging):
        """setup_local_logging() でも例外メッセージに既存ハンドラーの情報が含まれる。"""
        external = logging.StreamHandler()
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError) as excinfo:
                setup_local_logging()
            assert "StreamHandler" in str(excinfo.value)
            assert "external.library" in str(excinfo.value)
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_setup_allow_existing_proceeds_with_warning(self, tmp_path, monkeypatch):
        """allow_existing=True なら外部ハンドラーがあっても処理が続行し、警告ログが出る。

        ``isolated_logging`` を使うと ``root.handlers.clear()`` で他テスト用の
        handler も外れてしまうので、ここでは手動で root.handlers を退避・復元し、
        自前の ``CaptureHandler`` を一時的に root に追加してログを記録する。
        """
        root_logger = logging.getLogger()
        original_handlers = root_logger.handlers[:]
        original_level = root_logger.level
        root_logger.handlers.clear()
        external = logging.StreamHandler()
        external.set_name("external.library")
        capture = _LogCapture()
        capture.setLevel(logging.WARNING)
        try:
            _prepare_site(monkeypatch, tmp_path)
            root_logger.addHandler(external)
            root_logger.addHandler(capture)

            setup_logging(Backoffice, allow_existing=True)

            # comken の handler が両方追加されている
            assert {h.name for h in root_logger.handlers} >= {
                CONSOLE_HANDLER_NAME,
                ENVIRONMENT_HANDLER_NAME,
            }
            # 外部ハンドラーはそのまま残っている
            assert external in root_logger.handlers
            # 警告ログに記録されている
            warning_texts = [record.getMessage() for record in capture.records]
            assert any("allow_existing=True" in t for t in warning_texts)
            assert any("external.library" in t for t in warning_texts)
        finally:
            root_logger.handlers.clear()
            root_logger.handlers.extend(original_handlers)
            root_logger.setLevel(original_level)
            external.close()

    def test_local_allow_existing_proceeds_with_warning(self, tmp_path, monkeypatch):
        """setup_local_logging() でも allow_existing=True なら外部ハンドラーが
        あっても処理が続行し警告が出る。

        詳細は ``test_setup_allow_existing_proceeds_with_warning`` を参照。
        """
        root_logger = logging.getLogger()
        original_handlers = root_logger.handlers[:]
        original_level = root_logger.level
        root_logger.handlers.clear()
        external = logging.StreamHandler()
        external.set_name("external.library")
        capture = _LogCapture()
        capture.setLevel(logging.WARNING)
        try:
            self._prepare_setup_local_logging(monkeypatch, tmp_path)
            root_logger.addHandler(external)
            root_logger.addHandler(capture)

            setup_local_logging(allow_existing=True)

            assert {h.name for h in root_logger.handlers} >= {
                CONSOLE_HANDLER_NAME,
                LOCAL_HANDLER_NAME,
            }
            assert external in root_logger.handlers
            warning_texts = [record.getMessage() for record in capture.records]
            assert any("allow_existing=True" in t for t in warning_texts)
        finally:
            root_logger.handlers.clear()
            root_logger.handlers.extend(original_handlers)
            root_logger.setLevel(original_level)
            external.close()

    def test_setup_allow_existing_still_raises_when_already_called(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """allow_existing=True でも comken が1度呼ばれた状態では例外のまま。"""
        _prepare_site(monkeypatch, tmp_path)
        setup_logging(Backoffice)

        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_logging(Backoffice, allow_existing=True)

    def test_local_allow_existing_still_raises_when_local_already_called(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """allow_existing=True でも setup_local_logging() を2回呼ぶと例外のまま。"""
        TestLocal()._prepare(monkeypatch, tmp_path)
        setup_local_logging()

        with pytest.raises(LoggingAlreadyConfiguredError):
            setup_local_logging(allow_existing=True)

    def test_conflict_message_mentions_allow_existing_workaround(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        """LoggingConflictError のメッセージが ``allow_existing=True`` での共存手段に言及する。

        利用者が次に何をすればよいか分からないと現場で詰まるので、メッセージ内に
        エスケープハッチ (allow_existing=True) への言及があることを保証する。
        """
        _prepare_site(monkeypatch, tmp_path)
        external = logging.StreamHandler()
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError) as excinfo:
                setup_logging(Backoffice)
            message = str(excinfo.value)
            assert "allow_existing=True" in message
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_conflict_message_tells_to_contact_admin(self, isolated_logging, tmp_path, monkeypatch):
        """LoggingConflictError のメッセージが「管理者へ連絡」する旨を含む。

        連絡先そのものは環境ごとに違うので書かないが、「管理者へ」が
        含まれていることを保証する（この例外は利用者コードでは解決しないため）。
        """
        _prepare_site(monkeypatch, tmp_path)
        external = logging.StreamHandler()
        external.set_name("external.library")
        isolated_logging.addHandler(external)
        try:
            with pytest.raises(LoggingConflictError) as excinfo:
                setup_logging(Backoffice)
            message = str(excinfo.value)
            assert "管理者" in message
        finally:
            isolated_logging.removeHandler(external)
            external.close()

    def test_format_external_handlers_emits_name_field_only_once(self):
        """_format_external_handlers() の各行で ``name=`` が1回しか現れない。

        旧実装では ``handler.name=None`` の StreamHandler に対して ``name=None`` と
        ``name=(未設定)`` が両方出ていた。名前が空のときの表記は handler の種類に
        よらず ``name=(未設定)`` に揃える（``set_name()`` を呼ばないライブラリが
        多く、``None`` がそのまま出ると読み手が戸惑うため）。``FileHandler`` は
        そのうえで ``path=`` を添える。
        """
        # StreamHandler / FileHandler は set_name を呼ばないと name は None のまま。
        stream_without_name = logging.StreamHandler()
        named_stream = logging.StreamHandler()
        named_stream.set_name("external.library")
        file_without_name = logging.FileHandler(os.devnull, encoding="utf-8")

        lines = _format_external_handlers([stream_without_name, named_stream, file_without_name])
        assert len(lines) == 3
        for line in lines:
            assert line.count("name=") == 1, line
        # 未設定の StreamHandler は日本語表記に統一されている。
        assert "name=(未設定)" in lines[0]
        assert "name=None" not in lines[0]
        # 名前付きはクォート付きで出る。
        assert "name='external.library'" in lines[1]
        # FileHandler も名前が空なら同じ表記。そのうえで出力先を添える。
        assert "name=(未設定)" in lines[2]
        assert "name=None" not in lines[2]
        assert "path=" in lines[2]

    def test_setup_allow_existing_writes_warning_to_comken_log_file(self, tmp_path, monkeypatch):
        """allow_existing=True のとき、警告が comken のログファイルに書かれている。

        警告が ``guard_root_handlers()`` の中で出ていた旧実装では、警告時点では
        comken の FileHandler がまだ root に付いていないため、ログファイルへ
        記録されず「何と共存したか」追跡できなかった。修正後は comken の
        handler を root に追加し終えてから警告が出るので、ファイルに警告が
        残ること自体が順序の証左になる。
        """
        root_logger = logging.getLogger()
        original_handlers = root_logger.handlers[:]
        original_level = root_logger.level
        root_logger.handlers.clear()
        external = logging.StreamHandler()
        external.set_name("external.library")
        external_descriptions = _format_external_handlers([external])
        try:
            _prepare_site(monkeypatch, tmp_path)
            root_logger.addHandler(external)

            setup_logging(Backoffice, allow_existing=True)

            # comken のファイル handler を取得し、ファイルを読み込む。
            file_handler = next(
                h
                for h in root_logger.handlers
                if isinstance(h, logging.FileHandler) and h.name == ENVIRONMENT_HANDLER_NAME
            )
            file_handler.flush()
            text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
            assert "WARNING" in text or "root logger に comken 以外" in text
            assert "allow_existing=True" in text
            assert "external.library" in text
            # ファイルに書かれた警告本文が、_format_external_handlers() の
            # 出力した行を含むことを確認（共食いではなく整合した内容が出ること）。
            for description in external_descriptions:
                assert description in text
        finally:
            root_logger.handlers.clear()
            root_logger.handlers.extend(original_handlers)
            root_logger.setLevel(original_level)
            external.close()

    def test_local_allow_existing_writes_warning_to_comken_log_file(self, tmp_path, monkeypatch):
        """setup_local_logging() でも allow_existing=True の警告が comken のログファイルに残る。"""
        root_logger = logging.getLogger()
        original_handlers = root_logger.handlers[:]
        original_level = root_logger.level
        root_logger.handlers.clear()
        external = logging.StreamHandler()
        external.set_name("external.library")
        external_descriptions = _format_external_handlers([external])
        try:
            self._prepare_setup_local_logging(monkeypatch, tmp_path)
            root_logger.addHandler(external)

            setup_local_logging(allow_existing=True)

            file_handler = next(
                h
                for h in root_logger.handlers
                if isinstance(h, logging.FileHandler) and h.name == LOCAL_HANDLER_NAME
            )
            file_handler.flush()
            text = Path(file_handler.baseFilename).read_text(encoding="utf-8")
            assert "allow_existing=True" in text
            assert "external.library" in text
            for description in external_descriptions:
                assert description in text
        finally:
            root_logger.handlers.clear()
            root_logger.handlers.extend(original_handlers)
            root_logger.setLevel(original_level)
            external.close()

    @staticmethod
    def _prepare_setup_local_logging(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """setup_local_logging() 用のテスト準備（TestLocal._prepare を流用）。"""
        logging.getLogger().handlers.clear()
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))


class TestExternalDebugFilter:
    """``with debug():`` の中で comken の handler が DEBUG まで通すようになっても、
    pip で入れた外部ライブラリの DEBUG だけ落ちることを確認する（HISTORY 36 章）。

    判定は ``record.pathname`` を ``sysconfig.get_paths()`` の
    ``stdlib`` / ``platstdlib`` / ``purelib`` / ``platlib`` のパスの包含で
    行い、``record.name`` が ``comken`` / ``comken.`` 起点でない DEBUG を
    落とす。 テストでは LogRecord を手で作って pathname と name を意図的に
    指定し、 comken が setup_local_logging() で付けた handler を経由して
    ログファイルへ書かれたかで判定する（filter の振る舞いを直接 assert しない
    — テスト用のフックをライブラリに足さないため）。
    """

    def _setup_local_logging_in_debug(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> Path:
        """``with debug():`` の中で setup_local_logging() を tmp_path へ向ける。"""
        logging.getLogger().handlers.clear()
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        monkeypatch.setattr(local_module, "today", lambda: date(2026, 8, 21))
        from comken.runtime import debug

        log_dir = tmp_path / "logs"
        with debug():
            setup_local_logging(path=log_dir)
        return log_dir

    def _read_log_file_text(self) -> str:
        """setup_local_logging() が書いたファイル handler のテキスト。"""
        file_handler = next(h for h in logging.getLogger().handlers if h.name == LOCAL_HANDLER_NAME)
        file_handler.flush()
        return Path(file_handler.baseFilename).read_text(encoding="utf-8")

    @staticmethod
    def _record(name: str, level: int, pathname: Path, message: str) -> logging.LogRecord:
        """pathname を指定して LogRecord を作る。

        テスト用ヘルパー。 Handler.handle() は Logger.handle() の内部経路を
        通すので logger の level チェックをスキップして record を直接渡せる。
        """
        return logging.LogRecord(
            name=name,
            level=level,
            pathname=str(pathname),
            lineno=1,
            msg=message,
            args=None,
            exc_info=None,
        )

    def test_external_library_debug_is_dropped(
        self, isolated_logging, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """``<purelib>/selenium/webdriver/remote/remote_connection.py`` からの
        DEBUG は comken のファイル handler 経由でファイルに出ない。

        selenium.webdriver.remote.remote_connection の logger と同じ name・pathname
        を再現した LogRecord を logger.handle() に流し、ファイルへ書かれたかを
        見る。 formatter は元メッセージをそのまま出すので、ファイルに
        ``selenium-debug-marker`` が無いことだけ確認すれば十分。
        """
        self._setup_local_logging_in_debug(tmp_path, monkeypatch)
        selenium_path = (
            Path(sysconfig.get_paths()["purelib"])
            / "selenium"
            / "webdriver"
            / "remote"
            / "remote_connection.py"
        )
        selenium_logger = logging.getLogger("selenium.webdriver.remote.remote_connection")

        selenium_logger.handle(
            self._record(
                "selenium.webdriver.remote.remote_connection",
                logging.DEBUG,
                selenium_path,
                "selenium-debug-marker-36alpha",
            )
        )

        text = self._read_log_file_text()
        assert "selenium-debug-marker-36alpha" not in text

    def test_external_library_warning_passes_through(
        self, isolated_logging, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """同じ selenium のパスからの WARNING はファイルに出る（外部 lib の
        警告を握り潰さない）。"""
        self._setup_local_logging_in_debug(tmp_path, monkeypatch)
        selenium_path = (
            Path(sysconfig.get_paths()["purelib"])
            / "selenium"
            / "webdriver"
            / "remote"
            / "remote_connection.py"
        )
        selenium_logger = logging.getLogger("selenium.webdriver.remote.remote_connection")

        selenium_logger.handle(
            self._record(
                "selenium.webdriver.remote.remote_connection",
                logging.WARNING,
                selenium_path,
                "selenium-warning-marker-36beta",
            )
        )

        text = self._read_log_file_text()
        assert "selenium-warning-marker-36beta" in text

    def test_comken_debug_passes_through(
        self, isolated_logging, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """comken パッケージ内から出した DEBUG（name ``comken.test.logger``、
        pathname は comken 配下）はファイルに出る。"""
        self._setup_local_logging_in_debug(tmp_path, monkeypatch)
        comken_path = (
            Path(__file__).resolve().parent.parent / "comken" / "core" / "logger" / "environment.py"
        )
        comken_logger = logging.getLogger("comken.test.logger")

        comken_logger.handle(
            self._record(
                "comken.test.logger",
                logging.DEBUG,
                comken_path,
                "comken-debug-marker-36gamma",
            )
        )

        text = self._read_log_file_text()
        assert "comken-debug-marker-36gamma" in text

    def test_user_project_debug_passes_through(
        self, isolated_logging, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """利用側プロジェクトの DEBUG（name ``src.run``、pathname は tmp_path 配下）
        はファイルに出る。"""
        self._setup_local_logging_in_debug(tmp_path, monkeypatch)
        user_path = tmp_path / "src" / "run.py"
        user_logger = logging.getLogger("src.run")

        user_logger.handle(
            self._record(
                "src.run",
                logging.DEBUG,
                user_path,
                "user-debug-marker-36delta",
            )
        )

        text = self._read_log_file_text()
        assert "user-debug-marker-36delta" in text

    def test_filter_is_shared_singleton_across_handlers(
        self, isolated_logging, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """comken が root に付けた console / environment / local の各 handler は
        すべて同じ external_debug_filter インスタンスを共有する。

        ``Handler.addFilter`` の同一性チェックで重複付与を防いでいるため、
        別の setup_*() から流れた handler でも二重に付かない形を保つ。
        """
        self._setup_local_logging_in_debug(tmp_path, monkeypatch)

        attached = [f for h in logging.getLogger().handlers for f in h.filters]
        assert external_debug_filter in attached
        # 同じインスタンスが複数回付与されていないこと（dedup されている）。
        assert attached.count(external_debug_filter) == len(logging.getLogger().handlers)

    def test_sibling_folder_with_shared_prefix_is_not_treated_as_external(
        self, isolated_logging, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """``<stdlib>`` に文字列を足しただけの「兄弟フォルダ」（例: ``Lib2``）は
        外部ライブラリの置き場所ではない。 パス区切りを含めない ``startswith``
        判定だと ``Lib2/x.py`` が ``Lib/`` 配下に誤認されて DEBUG が落ちるため、
        区切り文字まで含めた包含に直したあとの振る舞いを確認する。

        ``name`` は ``other.lib``（``comken`` 起点でない）を渡し、pathname を
        ``<stdlib> + "2"`` 配下の ``x.py`` にして DEBUG が出ることを確かめる
        （修正前の startswith だけの判定だと落ちる回帰の検出）。
        """
        self._setup_local_logging_in_debug(tmp_path, monkeypatch)
        sibling_path = Path(sysconfig.get_paths()["stdlib"] + "2") / "x.py"
        other_logger = logging.getLogger("other.lib")

        other_logger.handle(
            self._record(
                "other.lib",
                logging.DEBUG,
                sibling_path,
                "sibling-prefix-marker-36epsilon",
            )
        )

        text = self._read_log_file_text()
        assert "sibling-prefix-marker-36epsilon" in text

    def test_own_library_names_passes_through_and_prefix_match_is_strict(
        self, isolated_logging, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """``OWN_LIBRARY_NAMES`` に追加した社内ライブラリの DEBUG は pip 経由でも通る。

        ``environment.OWN_LIBRARY_NAMES`` を ``("comken", "inhouse")`` に差し替え、
        ``<purelib>/inhouse/x.py`` からの DEBUG（name ``inhouse.x``）が
        comken のファイル handler 経由でファイルに出ることを確認する。
        同時に、 ``inhousex.y`` （前方一致だが別名）は出ないことで、
        ``startswith(n + ".")`` の区切りを含む厳密一致を担保する。
        """
        import comken.core.logger.environment as environment_module

        monkeypatch.setattr(environment_module, "OWN_LIBRARY_NAMES", ("comken", "inhouse"))

        self._setup_local_logging_in_debug(tmp_path, monkeypatch)
        inhouse_path = Path(sysconfig.get_paths()["purelib"]) / "inhouse" / "x.py"
        inhouse_logger = logging.getLogger("inhouse.x")

        inhouse_logger.handle(
            self._record(
                "inhouse.x",
                logging.DEBUG,
                inhouse_path,
                "inhouse-debug-marker-37alpha",
            )
        )

        # 前方一致するだけの別名（"inhousex"）は出ないこと。
        prefix_logger = logging.getLogger("inhousex.y")
        prefix_logger.handle(
            self._record(
                "inhousex.y",
                logging.DEBUG,
                inhouse_path,
                "inhouse-prefix-marker-37beta",
            )
        )

        text = self._read_log_file_text()
        assert "inhouse-debug-marker-37alpha" in text
        assert "inhouse-prefix-marker-37beta" not in text
