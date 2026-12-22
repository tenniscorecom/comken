"""サイト雛形（comken/toolbox/browser/sites/_雛形/）のテスト。

このテストで守ること:

- **雛形がそのまま使える** — 一時フォルダの ``src/sites/sample_site/`` へコピーして
  import できる。**ブラウザは起動しない**（``SiteBase`` を ``with`` に入れない）。
- **★書き換えの案内が嘘ではない** — ``# ★書き換える:`` を付けた行は README の一覧に
  載っている。載っていないと「どこを直せばよいか」が分からなくなる。
- **import の書き方が壊れたら落ちる** — 相対 import に変えても、``src.sites.sample_site``
  以外のパスへ変えても、コピー先の import が壊れる（テストが落ちる）。
- **公開してよい内容だけ** — 実在する URL やパスワードの直書きを置かない。
"""

import ast
import importlib
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import get_type_hints
from unittest.mock import MagicMock
from urllib.parse import urlparse

import pytest
from selenium.common.exceptions import NoSuchElementException

from comken.toolbox.browser import (
    BrowserOptions,
    BrowserSession,
    DownloadDir,
    SiteBase,
    SitePage,
)
from comken.toolbox.browser.sites import SITES

_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = _ROOT / "comken" / "toolbox" / "browser" / "sites" / "_雛形"
SITE_DIR = TEMPLATE_DIR / "sample_site"

# 雛形の import はこの接頭辞で始まる絶対 import だけを使う（規約で相対 import は禁止）。
# フォルダ名を変えたときはこの接頭辞も直す（★書き換える: import パス）。
TEMPLATE_IMPORT_PREFIX = "src.sites.sample_site"

# 雛形の「直す場所」を示す印。README の一覧と1対1で対応する。
STAR_PREFIX = "★書き換える:"


# ── helpers ──────────────────────────────────────────────────────────────────


def _read(path: Path) -> str:
    """UTF-8 で読む（Windows の既定のコードページで読んでも壊れないように）。"""
    return path.read_text(encoding="utf-8")


def _template_files() -> list[Path]:
    """雛形の .py を全部（__pycache__ を除いて）。"""
    return sorted(p for p in SITE_DIR.rglob("*.py") if "__pycache__" not in p.parts)


def _star_markers() -> list[tuple[str, str]]:
    """(TEMPLATE_DIR からの相対パス, ★書き換え: の内容) を全ファイルから集める。"""
    markers: list[tuple[str, str]] = []
    for path in _template_files():
        rel = path.relative_to(TEMPLATE_DIR).as_posix()
        for line in _read(path).splitlines():
            stripped = line.strip()
            if not stripped.startswith("#"):
                continue
            text = stripped.lstrip("#").strip()
            if text.startswith(STAR_PREFIX):
                markers.append((rel, text))
    return markers


def _readme_rows() -> list[tuple[str, str]]:
    """README の一覧表から (ファイル, ★書き換え: の内容) の組を読む。"""
    rows: list[tuple[str, str]] = []
    for line in _read(TEMPLATE_DIR / "README.md").splitlines():
        if not line.startswith("| `sample_site/"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        rows.append((cells[0].strip("`"), cells[1]))
    return rows


def _imported_modules(path: Path) -> set[str]:
    """ファイルが import しているモジュール名（相対 import は空的文字で表す）。"""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(_read(path))):
        if isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
    return modules


def _make_session(tmp_path: Path) -> BrowserSession:
    """webdriver の部分だけをモックしたセッションを作る（ブラウザは起動しない）。

    ``tests/test_browser_sites_cms.py`` と同じ作り。``_driver`` を差し替えることで
    要素の操作を一切行わないまま、画面の遷移だけを確認できる。
    """
    session = BrowserSession(
        name="test",
        options=BrowserOptions(),
        download_dir=DownloadDir(path=tmp_path / "dl"),
        profile_dir=None,
    )
    session._driver = MagicMock()
    return session


class _FakeCredentials:
    """``Credentials`` の代わり。認証情報を固定値で返す（テスト専用）。

    本物の ``Credentials`` は DPAPI に保存された値を読むため、テストでは
    登録した内容を固定値で返すことにする（ログイン画面の入力を確認するためのもの）。
    """

    def __init__(self, site: str) -> None:
        self.site = site
        self.username = "user01"
        self.password = "dummy-password"


@pytest.fixture
def copied_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """雛形の ``sample_site/`` を一時フォルダの ``src/sites/sample_site/`` へコピーして読む。

    利用プロジェクトと同じ配置（``src/sites/<サイト名>/``）にして、
    ``src.sites.sample_site`` の import がそのまま通ることを確かめる。
    **ブラウザは起動しない**（``SiteBase`` を ``with`` に入れない）。
    """
    # `src` は他のライブラリやテストも使う可能性のある一般的な名前なので、
    # 既存の `src` パッケージを sys.modules から退避してから読み込む
    # （退避しないと、既存の `src` が読まれ「雛形の import が壊れた」と误解する）。
    saved = {
        name: module
        for name, module in sys.modules.items()
        if name == "src" or name.startswith("src.")
    }
    for name in saved:
        del sys.modules[name]

    project_root = tmp_path / "project"
    site_dir = project_root / "src" / "sites" / "sample_site"
    site_dir.parent.mkdir(parents=True)
    shutil.copytree(SITE_DIR, site_dir)
    # 利用プロジェクトと同じく、src/ と src/sites/ はパッケージとして扱う
    (project_root / "src" / "__init__.py").write_text("", encoding="utf-8")
    (project_root / "src" / "sites" / "__init__.py").write_text("", encoding="utf-8")

    monkeypatch.syspath_prepend(str(project_root))
    try:
        yield importlib.import_module("src.sites.sample_site.site")
    finally:
        for name in list(sys.modules):
            if name == "src" or name.startswith("src."):
                del sys.modules[name]
        sys.modules.update(saved)


# ── 1. 雛形の構成 ───────────────────────────────────────────────────────────


class TestTemplateLayout:
    """雛形が約束どおりフォルダとファイルで揃っていること。"""

    def test_expected_files_exist(self) -> None:
        """約束どおりの構成（README と sample_site/ と pages/）になっていること。

        「何を防いでいるか」: ファイルが足りないまま公開すると、
        初級エンジニアが「コピーして動く」と思って動かし、途中で初めて気づく。
        """
        expected = {
            "README.md",
            "sample_site/__init__.py",
            "sample_site/site.py",
            "sample_site/pages/__init__.py",
            "sample_site/pages/sample_page.py",
            "sample_site/pages/login_page.py",
            "sample_site/pages/home_page.py",
        }
        actual = {
            path.relative_to(TEMPLATE_DIR).as_posix()
            for path in TEMPLATE_DIR.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        }
        assert actual == expected

    def test_python_files_compile(self) -> None:
        """雛形の Python が構文エラーなくコンパイルできること。

        「何を防いでいるか」: 構文が壊れた雛形を配ると、コピーした瞬間に
        ImportError になり、原因がサンプル側にあると気づけない。
        """
        py_files = _template_files()
        assert py_files, "検査対象の .py が見つからない（雛形が空？）"
        for path in py_files:
            try:
                compile(_read(path), str(path), "exec")
            except SyntaxError as error:
                pytest.fail(f"{path.relative_to(TEMPLATE_DIR)} に構文エラー: {error}")

    def test_passes_ruff(self) -> None:
        """雛形が ruff check / ruff format --check を通ること。

        「何を防いでいるか」: 雛形のフォーマットが崩れていると、コピー先の
        プロジェクトで既に lint が落ちる。公開前に止める。
        """
        for args in (["check", str(SITE_DIR)], ["format", "--check", str(SITE_DIR)]):
            cmd = [sys.executable, "-m", "ruff", *args]
            try:
                result = subprocess.run(
                    cmd,
                    cwd=_ROOT,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
            except (FileNotFoundError, ModuleNotFoundError):
                pytest.skip("ruff がインストールされていない")
            if result.returncode == 0:
                continue
            pytest.fail(
                f"`{' '.join(cmd)}` が失敗:\nstdout: {result.stdout}\nstderr: {result.stderr}"
            )


# ── 2. コピーして import できること ─────────────────────────────────────────


class TestCopiedTemplate:
    """雛形を ``src/sites/sample_site/`` へコピーして読み込めることの確認。"""

    def test_site_class_is_sitebase_subclass(self, copied_site: ModuleType) -> None:
        """サイトクラスが SiteBase のサブクラスであること。"""
        assert issubclass(copied_site.SampleSite, SiteBase)

    def test_site_metadata_is_filled(self, copied_site: ModuleType) -> None:
        """``NAME`` / ``BASE_URL`` / ``OWNER`` が空でないこと。

        「何を防いでいるか」: ``OWNER`` が空だと SiteBase の起動時検査で止まる。
        止められるのは正しいが、雛形が「そのままでは止まる」状態で配られると
        初級エンジニアが詰まる。最低限の値は埋めておく。
        """
        assert copied_site.SampleSite.NAME
        assert copied_site.SampleSite.BASE_URL
        assert copied_site.SampleSite.OWNER

    def test_instantiating_site_does_not_start_browser(self, copied_site: ModuleType) -> None:
        """クラスを作っただけではブラウザが起動しないこと（``with`` に入れない）。"""
        site = copied_site.SampleSite()
        assert site.session is None

    def test_go_login_returns_login_page(self, copied_site: ModuleType) -> None:
        """``go_login()`` の戻り値型注釈が LoginPage であること。

        「何を防いでいるか」: 型注釈が切れていると、``go_login().login()`` の
        戻り値の型が分からなくなり、補完も検査も効かない。
        """
        login_module = importlib.import_module("src.sites.sample_site.pages.login_page")
        hints = get_type_hints(
            copied_site.SampleSite.go_login,
            localns={"LoginPage": login_module.LoginPage},
        )
        assert hints["return"] is login_module.LoginPage

    @pytest.mark.usefixtures("copied_site")
    def test_pages_inherit_site_page(self) -> None:
        """各画面クラスが SitePage（のサブクラス）を継承していること。"""
        for name in ("sample_page", "login_page", "home_page"):
            module = importlib.import_module(f"src.sites.sample_site.pages.{name}")
            # import した先（comken 側の SitePage など）を数えないよう、
            # このファイルで定義したクラスだけを見る
            defined = [
                value
                for value in vars(module).values()
                if isinstance(value, type) and value.__module__ == module.__name__
            ]
            assert defined, f"{name}: 画面クラスが1つも無い"
            for class_name in defined:
                assert issubclass(class_name, SitePage), f"{name}: {class_name.__name__}"

    def test_go_login_opens_login_path(self, copied_site: ModuleType, tmp_path: Path) -> None:
        """``go_login()`` がログイン画面の URL を開くこと。

        「何を防いでいるか」: ``BASE_URL`` とログイン画面の URL のつなぎ方を
        直した拍子に、開くべき URL が変わる事故がある。ブラウザは起動せず、
        webdriver の部分だけをモックして確かめる。
        """
        login_module = importlib.import_module("src.sites.sample_site.pages.login_page")
        session = _make_session(tmp_path)
        site = copied_site.SampleSite()
        site.session = session
        session._site = site

        page = site.go_login()

        assert isinstance(page, login_module.LoginPage)
        session._driver.get.assert_called_once_with(
            f"{copied_site.SampleSite.BASE_URL}{login_module.LoginPage.PATH}"
        )

    def test_login_types_credentials_and_returns_home_page(
        self, copied_site: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``login()`` が Credentials の値を入力し、HomePage を返すこと。

        「何を防いでいるか」: 認証情報の読み込み元（Credentials）や、入力した
        あとの戻り値（HomePage）が壊れても、ブラウザを起動しないと気づけない。
        ブラウザは起動せず、webdriver の部分だけをモックして確かめる。
        """
        login_module = importlib.import_module("src.sites.sample_site.pages.login_page")
        home_module = importlib.import_module("src.sites.sample_site.pages.home_page")
        monkeypatch.setattr(login_module, "Credentials", _FakeCredentials)

        session = _make_session(tmp_path)
        # 要素が見つからない状態（= エラー表示なし）にし、ログイン成功を通す
        session._driver.find_element.side_effect = NoSuchElementException()
        site = copied_site.SampleSite()
        site.session = session
        session._site = site

        page = site.to(login_module.LoginPage)
        # 要素の待機を素通りさせる（待ち時間をかけないため）
        page._wait = MagicMock()

        result = page.login()

        assert isinstance(result, home_module.HomePage)
        typed = [
            mock_call.args[0]
            for mock_call in page._wait.until.return_value.send_keys.call_args_list
        ]
        assert typed == ["user01", "dummy-password"]


# ── 3. import の書き方が壊れたら落ちること ─────────────────────────────────


class TestImportStyle:
    """雛形の import の書き方の確認。

    ここを壊す（相対 import にする・別のパスへ変える）と、コピー先の
    ``import`` が壊れて上のテストが落ちる。
    """

    def test_no_relative_imports(self) -> None:
        """相対 import を使っていないこと（規約で禁止）。"""
        for path in _template_files():
            for module in _imported_modules(path):
                assert not module.startswith("."), (
                    f"{path.relative_to(TEMPLATE_DIR)}: 相対 import は禁止（{module}）"
                )

    def test_project_imports_use_the_template_prefix(self) -> None:
        """利用プロジェクト側の import は ``src.sites.sample_site`` で始まること。"""
        for path in _template_files():
            for module in _imported_modules(path):
                if module.split(".")[0] != "src":
                    continue
                assert module.startswith(TEMPLATE_IMPORT_PREFIX), (
                    f"{path.relative_to(TEMPLATE_DIR)}: import は "
                    f"{TEMPLATE_IMPORT_PREFIX} で始めること（実際: {module}）"
                )

    def test_login_page_imports_the_expected_modules(self) -> None:
        """login_page.py が共通画面とログイン後の画面を import していること。"""
        imported = _imported_modules(SITE_DIR / "pages" / "login_page.py")
        assert f"{TEMPLATE_IMPORT_PREFIX}.pages.sample_page" in imported
        assert f"{TEMPLATE_IMPORT_PREFIX}.pages.home_page" in imported

    def test_site_module_imports_login_page(self) -> None:
        """site.py がログイン画面を import していること（型注釈・実行時とも）。"""
        imported = _imported_modules(SITE_DIR / "site.py")
        assert f"{TEMPLATE_IMPORT_PREFIX}.pages.login_page" in imported


# ── 4. ★書き換えの案内が README と一致していること ─────────────────────────


class TestStarMarkers:
    """「直す場所」の印と README の一覧が一致していること。"""

    def test_star_markers_exist(self) -> None:
        """★印が1つ以上あること（直すべき場所の案内が足りない）。"""
        assert _star_markers(), "★書き換える: が1つも無い（直すべき場所の案内がない）"

    def test_star_markers_are_listed_in_readme(self) -> None:
        """★印を付けた行が README の一覧に載っていること。"""
        markers = set(_star_markers())
        rows = set(_readme_rows())
        assert markers, "★書き換える: が1つも無い"
        missing = sorted(markers - rows)
        assert not missing, f"README の一覧に載っていない ★ がある: {missing}"

    def test_readme_lists_only_existing_markers(self) -> None:
        """README の一覧に、実在しない ★ が載っていないこと。"""
        markers = set(_star_markers())
        rows = set(_readme_rows())
        extra = sorted(rows - markers)
        assert not extra, f"README の一覧に対応する行が無い: {extra}"


# ── 5. 公開してよい内容だけであること ───────────────────────────────────────


class TestPublishableContent:
    """雛形の中に漏らしてはいけない値が無いこと。"""

    def test_base_url_uses_a_non_existent_domain(self, copied_site: ModuleType) -> None:
        """``BASE_URL`` が実在しない例示ドメイン（``.invalid``）であること。

        「何を防いでいるか」: 実在する社内システムの URL を雛形へ入れると、
        公開した時点で社内システムの存在が漏れる。
        """
        base_url = copied_site.SampleSite.BASE_URL
        assert base_url.startswith("https://")
        assert urlparse(base_url).netloc.endswith(".invalid"), base_url

    def test_no_real_urls_in_template(self) -> None:
        """雛形の中に実在する URL が無いこと。"""
        for path in sorted(p for p in TEMPLATE_DIR.rglob("*") if p.is_file()):
            for url in re.findall(r"https?://[^\s`\"'）)]+", _read(path)):
                host = urlparse(url).netloc
                assert host.endswith(".invalid"), f"{path.name}: 実在しない URL を使うこと: {url}"

    def test_password_is_read_from_credentials(self) -> None:
        """パスワードを直書きせず、Credentials から読んでいること。

        「何を防いでいるか」: パスワードがコードや設定ファイルに載ると、
        共有フォルダやメールで広く広まる。共通規約 10 章の方針。
        """
        login_text = _read(SITE_DIR / "pages" / "login_page.py")
        assert "Credentials" in login_text
        assert "cred.username" in login_text
        assert "cred.password" in login_text
        for path in _template_files():
            text = _read(path)
            assert re.search(r"password\s*=\s*[\"']", text, re.IGNORECASE) is None, (
                f"{path.relative_to(TEMPLATE_DIR)}: パスワードの直書きをしない"
            )


# ── 6. 雛形は公認サイトとして登録されていない ─────────────────────────────────


class TestTemplateNotRegistered:
    """雛形がライブラリ公認のサイト一覧に入っていないことの確認。"""

    def test_sample_site_is_not_in_sites(self, copied_site: ModuleType) -> None:
        """雛形の ``SampleSite`` が ``SITES`` に入っていないこと（名前・クラス名とも）。

        「何を防いでいるか」: 雛形は ``_`` で始まるフォルダ（``_雛形/``）に置くため、
        ``find_subclasses()`` が拾わない。ここに登録されると、ライブラリ公認のサイト一覧に
        ダミーが混ざり、``SiteBase`` の名前重複検査も誤爆する。
        """
        registered_names = {site.NAME for site in SITES}
        registered_class_names = {site.__name__ for site in SITES}

        assert copied_site.SampleSite.NAME not in registered_names, (
            f"雛形の {copied_site.SampleSite.NAME} が SITES に入っています"
        )
        assert copied_site.SampleSite.__name__ not in registered_class_names, (
            f"雛形の {copied_site.SampleSite.__name__} が SITES に入っています"
        )
