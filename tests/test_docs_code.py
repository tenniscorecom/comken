"""文書のコード例・リンク・公開 API 一覧が実装と食い違っていないか検証する。

サンプルコードは環境（Excel・ブラウザ）がないと実行まではできないため、
ここでは compile() による構文チェックを行う（タイプミス・インデント崩れ・未閉じ括弧を検出）。
実際に動くことの担保は test_examples.py（オフライン例の実行）が担う。
"""

import ast
import importlib
import re
import subprocess
from pathlib import Path

import export_for_chat
import pytest

from comken.tools import errors_doc

_ROOT = Path(__file__).resolve().parent.parent


def _git_tracked(pattern: str) -> list[Path] | None:
    """``git ls-files -z -- <pattern>`` を実行し、git 管理下のファイルを
    ``_ROOT`` 起点の ``Path`` リストで返す。git が無い・失敗時は ``None``。"""
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z", "--", pattern],
            cwd=_ROOT,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    text = result.stdout.decode("utf-8", errors="replace")
    return [_ROOT / name for name in text.split("\x00") if name]


# pytest --basetemp で指定した作業ディレクトリ（.pytest-tmp/）はテスト用の一時領域で、
# リポジトリのドキュメントとしては存在しないので走査対象外にする。
# test_batch_files.py と同じ除外セットを使う。
# ``comken_bundle/`` も対象外: export_for_chat.py が既定で生成する結合資料フォルダで、
# 削除済み名（pdf 等）や相対リンク（../../README.md）を含むため、 ここで検査すると
# 「中身に含まれる名前すべて」を検査対象にできない（バンドル用の検証は
# tests/test_export_for_chat.py が別途担う）。
def _list_docs() -> list[Path]:
    """git 管理下の ``*.md`` を ``_ROOT`` 起点の ``Path`` で列挙する。

    リポジトリ全体を ``rglob`` すると、``.venv/`` など ``.gitignore`` の対象が
    検査に巻き込まれ、``.venv/Lib/site-packages/.../NOTICE.md`` のようなリンクが
    「リンク先がありません」で落ちる。git が使える環境では ``git ls-files`` の
    結果を使い、git が無い・失敗した場合だけ元の ``rglob`` 走査へ戻る。"""
    tracked = _git_tracked("*.md")
    if tracked is not None:
        # git 管理下のファイルだけ列挙すれば ``.git``・``.pytest-tmp``・
        # ``comken_bundle`` は最初から含まれない（``.gitignore`` で除外済みのため）。
        # ``CODEX_TASK.md`` は実装側の理由で個別に除外する（rglob フォールバックでも
        # 同じ除外を保つ）。
        return sorted(path for path in tracked if path.name != "CODEX_TASK.md")
    return [
        path
        for path in _ROOT.rglob("*.md")
        if ".git" not in path.parts
        and ".pytest-tmp" not in path.parts
        and "comken_bundle" not in path.parts
        and path.name != "CODEX_TASK.md"
    ]


_DOCS = _list_docs()

# Markdown のフェンス規則（CommonMark）に倣う。
# - 開き: 行頭のバッククォート3つ以上 + 言語名
# - 閉じ: 行頭に**開きと同じ以上の長さ**のバッククォートだけがある行
# 開きより短いフェンスは閉じにならない。コードのなかに Markdown のフェンス
# そのものを文字列として含む Python（tools/office_inventory.md など）は、
# ここで切れてしまわない。
_CODE_BLOCK = re.compile(
    r"^(?P<fence>`{3,})python(?P<skip>[ \t]+skip)?[ \t]*\n"
    r"(?P<code>.*?)"
    r"^(?P=fence)`*[ \t]*$",
    re.DOTALL | re.MULTILINE,
)
_ANY_FENCED_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]*]\(([^)]+)\)")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
_REMOVED_NAMES = (
    "pdf",
    "setup_logger",
    "ExcelFile",
    "FileNameBuilder",
    "DateNameBuilder",
    "DateFileFinder",
    "cleanup_stale_tmp",
    "transfer_by_key",
    "used_last_row",
    "count_a",
    "core.holidays",
    "strip_spaces",
    "truncated_today",
)


def _code_blocks(text: str) -> list[tuple[str, bool]]:
    """テキスト中の Python コードブロックを (コード, skip マーカー付きか) で返す。"""
    return [
        (match.group("code"), match.group("skip") is not None)
        for match in _CODE_BLOCK.finditer(text)
    ]


def _python_blocks() -> list:
    blocks = []
    for doc in _DOCS:
        if not doc.exists():
            continue
        for i, (code, skip_marker) in enumerate(_code_blocks(doc.read_text(encoding="utf-8"))):
            blocks.append(
                pytest.param(
                    code,
                    skip_marker,
                    id=f"{doc.name}#{i + 1}",
                )
            )
    return blocks


def test_all_comken_modules_start_docstring_with_their_path() -> None:
    """全モジュールを開いた瞬間に、どのファイルの説明か判断できる。"""
    missing = []
    for path in sorted((_ROOT / "comken").rglob("*.py")):
        # `templates/` はプロジェクト雛形として配布される素のファイル群。
        # comken パッケージの一部ではないので対象外
        if "templates" in path.parts or "_雛形" in path.parts:  # sites/_雛形/ も雛形
            continue
        relative_path = path.relative_to(_ROOT).as_posix()
        docstring = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8")), clean=False)
        first_line = docstring.splitlines()[0] if docstring else ""
        if not first_line.startswith(f"{relative_path} — "):
            missing.append(relative_path)
    assert not missing, f"先頭docstringにファイルパスがありません: {missing}"


def test_all_named_comken_classes_and_functions_have_docstrings() -> None:
    """利用者が名前から辿るクラス・関数には説明を必須にする。"""
    missing = []
    for path in sorted((_ROOT / "comken").rglob("*.py")):
        # `templates/` は雛形ファイル群。雛形内に作られたクラスの docstring は
        # 利用者向けではなくサンプル用のため、対象外
        if "templates" in path.parts or "_雛形" in path.parts:  # sites/_雛形/ も雛形
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("_"):
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                (isinstance(d, ast.Name) and d.id == "overload")
                or (isinstance(d, ast.Attribute) and d.attr == "overload")
                for d in node.decorator_list
            ):
                # @overload のスタブ宣言は型シグネチャだけの役割で、実装本体
                # （docstring を持つ）が別に必ず存在するため対象外にする。
                continue
            if ast.get_docstring(node) is None:
                missing.append(f"{path.relative_to(_ROOT).as_posix()}:{node.lineno} {node.name}")
    assert not missing, f"docstringがないクラス・関数があります: {missing}"


@pytest.mark.parametrize("code,skip_marker", _python_blocks())
def test_python_code_block_compiles(code, skip_marker):
    """ドキュメントの ```python ブロックが構文エラーなくコンパイルできる。

    抜粋を ``...`` で表現すると正当な ``def load(self) -> Iterable[Holiday]: ...`` のような
    コードまで素通りするため、 スキップは明示マーカー (``\\`\\`\\`python skip``) で
    行う。 マーカーが付いたブロックだけスキップし、 それ以外は **全部コンパイル検証** する。
    """
    if skip_marker:
        pytest.skip("ドキュメントで skip マーカーが付いたブロック")
    compile(code, "<doc>", "exec")


def test_code_block_closes_at_fence_of_same_or_longer_length() -> None:
    """コードブロックは「開きフェンスと同じ以上の長さのフェンス」で閉じる。

    Markdown の仕様では、開きより短いフェンスは閉じにならない。
    コードのなかに Markdown のフェンス（````）を文字列として含む Python が
    あるため、この違いがそのまま「コードが途中で切れる」不具合になる。
    """
    # 開き5個・本文中の4個：4個では閉じない
    blocks = _code_blocks("`````python\nx = 1\n````\ny = 2\n`````\n")
    assert len(blocks) == 1
    code, skip_marker = blocks[0]
    assert not skip_marker
    assert code == "x = 1\n````\ny = 2\n"

    # 開き3個・閉じ5個：5個は閉じる
    blocks = _code_blocks("```python\nx = 1\n`````\n")
    assert len(blocks) == 1
    code, _skip_marker = blocks[0]
    assert code == "x = 1\n"


def test_tool_doc_code_block_is_not_cut_at_inner_fence() -> None:
    """`tools/office_inventory.md` のコードブロックは最後まで取り出される。

    このスクリプトは Markdown のフェンス（````）を文字列として含むため、
    途中で切れると SyntaxError になる。上の構文チェックは「通るか否か」しか
    見ないので、切り落とされていないこと自体をここで押さえる。
    """
    doc = _ROOT / "tools" / "office_inventory.md"
    blocks = _code_blocks(doc.read_text(encoding="utf-8"))
    assert len(blocks) == 1
    code, _skip_marker = blocks[0]
    # コードのなかの Markdown フェンスまで取り出せている
    assert "````" in code
    # スクリプトの末尾まで取り出せている
    assert code.rstrip().endswith("main()")


def _all_names(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets
        ):
            return ast.literal_eval(node.value)
    return []


def _anchor(heading: str) -> str:
    """GitHub Markdown と同じ要領で、見出しからリンク用アンカーを作る。"""
    heading = re.sub(r"[^\w\s-]", "", heading.lower())
    return re.sub(r"\s+", "-", heading.strip())


def test_exception_guide_covers_all_public_exceptions():
    guide = (_ROOT / "docs" / "ERRORS.md").read_text(encoding="utf-8")
    names = _all_names(_ROOT / "comken" / "exceptions" / "__init__.py")

    # NOTE: 件数は直書きしない。下の網羅チェックで目的は満たせており、
    #       件数だけ固定すると API を1つ足すたびに無関係な失敗が出る。
    assert names, "公開例外を読み取れていない（__all__ の解析に失敗している）"
    assert not [name for name in names if f"`{name}`" not in guide]
    assert guide == errors_doc._merged_errors_text(guide)


def test_all_public_exceptions_have_treatment():
    """例外追加時に、非エンジニア向けの対処を書き忘れていない。"""
    names = _all_names(_ROOT / "comken" / "exceptions" / "__init__.py")
    missing = []
    for name in names:
        exception = getattr(errors_doc.exceptions, name)
        try:
            errors_doc._exception_details(exception)
        except ValueError:
            missing.append(name)
    assert not missing


def _parse_tree_line(line: str) -> tuple[int, str] | None:
    """ツリー1行を (level, name) に分解する。ツリー行でなければ None。"""
    prefix_len = 0
    while line[prefix_len : prefix_len + 4] == "│   ":
        prefix_len += 4
    rest = line[prefix_len:]

    if rest.startswith("├── ") or rest.startswith("└── "):
        return prefix_len // 4 + 1, rest[4:].split()[0]

    stripped = line.strip()
    if not stripped:
        return None  # 空行はスキップ
    # ルート候補（マーカー無し・非空）— 呼び出し側で「最初の1件だけ」を管理する
    return 0, stripped.split()[0]


def _parse_exception_tree(docstring: str) -> tuple[dict[str, str | None], str | None]:
    """`comken/exceptions/__init__.py` の冒頭 docstring ツリーを解析する。

    解析ルール:
        - ツリーはファイル説明文の直後の **空行以降** から始まる
        - 行頭の `│   ` を1段のインデントとする（ASCII 罫線の縦線）
        - `├── ` / `└── ` の次の単語が例外名（後ろのコメントは読み飛ばす）
        - ルート（`ComkenError`）はインデント無しで1行だけ

    Returns:
        (parent_map, root_name)
        parent_map: 例外名 → 親クラス名（ルートは None）
        root_name: ルート（`ComkenError` であるべき）
    """
    parent: dict[str, str | None] = {}
    root: str | None = None
    stack: list[tuple[str, int]] = []  # (name, level)
    started = False  # 最初の空行を過ぎてからツリーが始まる

    for line in docstring.splitlines():
        if not started:
            if not line.strip():
                started = True
            continue

        parsed = _parse_tree_line(line)
        if parsed is None:
            continue  # ツリー末尾の空行など
        level, _name = parsed

        if level == 0:
            # ルート候補: 先頭の1件だけ採用し、以降の非マーカー行は読み飛ばす
            if root is not None:
                continue
            name = _name
            root = name
        else:
            name = _name

        while stack and stack[-1][1] >= level:
            stack.pop()

        if stack:
            parent[name] = stack[-1][0]
        else:
            parent[name] = None
            if root is None:
                root = name

        stack.append((name, level))

    return parent, root


def test_exception_docstring_tree_matches_public_api():
    """`comken/exceptions/__init__.py` の冒頭 docstring ツリーが、
    `__all__` の例外名集合と**完全に一致**し、
    ツリーが表す継承関係が実際の継承関係と一致することを検証する。
    """
    init = _ROOT / "comken" / "exceptions" / "__init__.py"
    tree = ast.parse(init.read_text(encoding="utf-8"))
    docstring = ast.get_docstring(tree, clean=False)
    assert docstring is not None, "exceptions/__init__.py の冒頭に docstring がない"

    parent, root = _parse_exception_tree(docstring)

    expected_names = set(_all_names(init))
    tree_names = set(parent)

    missing_in_tree = expected_names - tree_names
    extra_in_tree = tree_names - expected_names
    assert not missing_in_tree, f"docstring ツリーに無い公開例外: {sorted(missing_in_tree)}"
    assert not extra_in_tree, (
        f"docstring ツリーにだけある名前（__all__ に無い）: {sorted(extra_in_tree)}"
    )

    assert root is not None, "docstring ツリーのルート（先頭のインデント無し行）が見つからない"
    assert root == "ComkenError", f"ルートは ComkenError であるべき、実際: {root!r}"

    exceptions_module = importlib.import_module("comken.exceptions")
    for name, declared_parent in parent.items():
        cls = getattr(exceptions_module, name)
        actual_parent_name = cls.__bases__[0].__name__
        if name == root:
            assert declared_parent is None, (
                f"ルート {name} にツリー上で親が書かれている: {declared_parent}"
            )
            assert actual_parent_name == "Exception", (
                f"ルート {name} の継承元が Exception ではない: {actual_parent_name}"
            )
            continue
        assert declared_parent is not None, f"{name} はツリー上で親の下に書かれているべき"
        assert actual_parent_name == declared_parent, (
            f"{name} は {actual_parent_name} を継承しているが、"
            f"ツリーでは {declared_parent} の下にある"
        )


def test_generated_api_covers_all_public_api():
    api = export_for_chat._api_text()
    init_files = [
        _ROOT / "comken" / "__init__.py",
        *(_ROOT / "comken").glob("*/__init__.py"),
        *(_ROOT / "comken" / "toolbox").glob("*/__init__.py"),
        *(_ROOT / "comken" / "services").glob("*/__init__.py"),
        _ROOT / "comken" / "core" / "files" / "__init__.py",
    ]
    names = []
    for path in init_files:
        if path.parent.name == "exceptions":
            continue
        names.extend(name for name in _all_names(path) if name not in names)

    assert names, "公開 API を読み取れていない（__all__ の解析に失敗している）"
    assert not [name for name in names if f"`{name}`" not in api]


@pytest.mark.parametrize("doc", _DOCS, ids=lambda path: str(path.relative_to(_ROOT)))
def test_removed_names_do_not_remain_in_docs(doc):
    if doc.name == "API.md":
        pytest.skip("docstring 全文から作る生成物では、通常語や例外名の部分一致を許容する")
    if doc.name == "HISTORY.md":
        # 設計判断の履歴なので、旧クラス名・新名・理由がそのまま残ってよい
        pytest.skip("HISTORY は設計判断の履歴。旧名を新名と並べて書いてよい")
    text = doc.read_text(encoding="utf-8")
    found = [
        name
        for name in _REMOVED_NAMES
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE)
    ]
    assert not found


@pytest.mark.parametrize("doc", _DOCS, ids=lambda path: str(path.relative_to(_ROOT)))
def test_markdown_relative_links_resolve(doc):
    text = doc.read_text(encoding="utf-8")
    headings = {_anchor(heading) for heading in _HEADING.findall(text)}

    # フェンスコードブロック内の `[...]  (...)` 風の文字列（PEP 695 のジェネリック関数
    # シグネチャ ``def f[T](x: Callable[T, ...])`` など）を Markdown リンクと誤認しないよう、
    # リンク検出の対象からはコードブロックを除く。
    text_without_code = _ANY_FENCED_BLOCK.sub("", text)
    for raw_target in _MARKDOWN_LINK.findall(text_without_code):
        target = raw_target.strip("<>")
        if "://" in target:
            continue

        file_part, _, anchor = target.partition("#")
        linked_doc = doc if not file_part else (doc.parent / file_part).resolve()
        assert linked_doc.exists(), f"{doc}: リンク先がありません: {target}"

        if anchor and linked_doc.suffix.lower() == ".md":
            linked_text = linked_doc.read_text(encoding="utf-8")
            linked_headings = (
                headings
                if linked_doc == doc
                else {_anchor(heading) for heading in _HEADING.findall(linked_text)}
            )
            assert anchor in linked_headings, f"{doc}: アンカーがありません: {target}"


@pytest.mark.parametrize("doc", _DOCS, ids=lambda path: str(path.relative_to(_ROOT)))
def test_documented_protected_files_exist(doc):
    """配置手順に書いた「保護するファイル」が実在すること。

    `git update-index --skip-worktree <path>` は、**配置のときに人が打つコマンド**。
    ここに実在しないファイルが残っていると、その場で `fatal: Unable to mark file`
    になって手が止まる。実際、社内固有の値の置き場所を `settings.py` から
    コード直書きへ戻したあと（2026-08-15）、手順の側だけ古い名前のまま残っていた。

    撤去済み名の検出（`_REMOVED_NAMES`）では捕まえられない。あちらは「その名前を
    使うな」の検査で、**設計の経緯として過去の名前に触れる文章まで落としてしまう**
    （やめた案を履歴として残すのは、このリポジトリでは資産のほう）。
    ここでは「手順に出てくるパスが今もあるか」だけを見る。
    """
    text = doc.read_text(encoding="utf-8")
    for path_text in re.findall(r"git update-index --skip-worktree\s+(\S+)", text):
        candidate = path_text.strip("`\"'")
        # **リポジトリ内のパスを指しているものだけ**を見る。コマンドの説明で
        # `--skip-worktree ファイル` のように書いてある箇所（Git の使い方を
        # 紹介する文章など）まで実在を求めると、説明が書けなくなる
        if not candidate.startswith(("comken/", "tools/", "templates/", "tests/", "docs/")):
            continue
        assert (_ROOT / candidate).exists(), (
            f"{doc.relative_to(_ROOT)}: 配置手順が実在しないファイルを指しています: {path_text}"
        )


def test_architecture_protects_all_files_written_at_deployment():
    """ARCHITECTURE.md の配置手順が「配置時に書き換える2ファイル」を全部守っていること。

    配置手順は README から ARCHITECTURE.md へ寄せた。ここは
    「社内固有の値を書いた3ファイル」と書きながら、
    ``git update-index --skip-worktree`` の例が 2 行しかなく、
    ``comken/services/salesforce_downloader/paths.py`` が漏れていた
    （タグを切り替えると社内固有の値が消える）。
    """
    architecture = (_ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")

    section = architecture.split("### 配置時に書き換える2ファイル", 1)[1].split("\n### ", 1)[0]
    expected = set(re.findall(r"^- `(comken/[^`]+)`", section, re.MULTILINE))
    protected = set(re.findall(r"git update-index --skip-worktree\s+(\S+)", architecture))

    assert expected, "ARCHITECTURE.md から書き換えるファイルが読めなかった"
    assert expected <= protected, (
        "ARCHITECTURE.md の配置手順が、書き換えるファイルの一部を守っていません: "
        f"{sorted(expected - protected)}"
    )
