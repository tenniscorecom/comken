"""
Config クラスのテスト。

実行方法:
    リポジトリのルートで python -m pytest tests/ -v
"""

import ast
import logging
import sys
from pathlib import Path
from typing import cast

import pytest

from comken.core.config import Config
from comken.exceptions import ComkenError, ConfigError
from tests.state_reset import reset_cached_config


@pytest.fixture(autouse=True)
def _reset_default_config_cache():
    """``from comken import config`` 用の遅延シングルトンキャッシュを破棄する。

    `__getattr__` の修正前は ``Config()`` が毎回新規構築されていたため、
    テスト間のキャッシュリークは顕在化しなかった。修正後は ``_get_cached_default_config``
    が ``(path, mtime_ns, size)`` 単位で再利用するため、 ``tmp_path`` が
    テストごとに違う ``config.ini`` を指しても前のキャッシュが残っていると
    別テストの設定が漏れる。各テストの前後で明示的に破棄して、
    「テストごとに別の config.ini を読む」形を担保する。
    """
    reset_cached_config()
    try:
        yield
    finally:
        reset_cached_config()


# .pyi 内で「型注釈に書かれた Name」が、その .pyi の import か組み込みで
# すべて解決できているか検査するヘルパー。Path のような外部名を書き出しながら
# import を忘れる「静かに補完が落ちる」バグを捕まえるのが目的。
_BUILTIN_TYPE_NAMES = {
    "bool",
    "int",
    "float",
    "str",
    "list",
    "dict",
    "tuple",
    "set",
    "type",
    "object",
    "None",
    "bytes",
    "complex",
    "frozenset",
}


def _collect_annotation_names(tree: ast.AST) -> set[str]:
    """AST ツリーから型注釈（AnnAssign / arg / 戻り値）に現れる Name を集める。"""
    used: set[str] = set()

    def walk(node: ast.AST) -> None:
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Subscript):
            walk(node.value)
            walk(node.slice)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            # `str | Path` のような union 表現
            walk(node.left)
            walk(node.right)
        elif isinstance(node, ast.Tuple):
            for elt in node.elts:
                walk(elt)
        # ast.Constant / ast.Attribute は型注釈で Name として解決される対象ではないので無視

    for node in ast.walk(tree):
        ann = _annotation_of(node)
        if ann is not None:
            walk(ann)
    return used


def _annotation_of(node: ast.AST) -> ast.AST | None:
    """指定ノードが持つ型注釈（あれば）を返す。なければ None。"""
    if isinstance(node, ast.AnnAssign):
        return node.annotation
    if isinstance(node, ast.arg):
        return node.annotation
    if isinstance(node, ast.FunctionDef):
        return node.returns
    return None


def _assert_stub_self_contained(text: str) -> None:
    """スタブ内で import / 定義されていない型名があったらテストを失敗させる。"""
    tree = ast.parse(text)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.asname or alias.name.split(".")[0])
    defined = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
    used = _collect_annotation_names(tree)

    missing = used - _BUILTIN_TYPE_NAMES - imported - defined
    assert not missing, (
        f"スタブ内で import も定義もない型: {sorted(missing)}\n--- スタブ全体 ---\n{text}"
    )


class TestConfigMissingFile:
    def test_missing_file_raises_config_error(self, tmp_path):
        """config.ini が存在しない場合は ComkenError で即エラーになることを確認する。

        （configparser は黙って空になるため、後の分かりにくい AttributeError を防ぐ）
        """
        with pytest.raises(ComkenError, match=r"config\.ini.*が見つかりません"):
            Config(tmp_path / "config.ini")


class TestConfigBasic:
    """Config の基本的な読み込みのテスト。"""

    def test_config_does_not_emit_version_log(self, tmp_path, caplog):
        """``Config(path)`` だけではバージョンのログを出しません。

        バージョンの記録は config ではなく ``setup_logging()`` /
        ``setup_local_logging()`` の責務です（27 章出力ログのこと）。 config.ini
        を読んだだけで INFO ログが出ると、ログ設定前に出したログは捨てられる
        のに「出した」印だけが立ち、あとでログを設定しても出ない事故が起きた
        ため、 config からは出さない形に戻しました（cf. HISTORY.md 27 章）。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nK = value\n", encoding="utf-8")

        with caplog.at_level(logging.INFO, logger="comken.core.config"):
            Config(ini)
            Config(ini)

        assert "comken v" not in caplog.text

    def test_reads_string_value(self, tmp_path):
        """文字列の設定値を正しく読み込めることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[SECTION]\nKEY = hello\n", encoding="utf-8")
        config = Config(ini)
        assert config.SECTION.KEY == "hello"

    def test_underscore_names_are_read(self, tmp_path):
        """アンダースコアを含む名前を読み込めることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[MY_SECTION]\nMY_KEY = value\n", encoding="utf-8")
        config = Config(ini)
        assert config.MY_SECTION.MY_KEY == "value"

    def test_lowercase_section_raises(self, tmp_path):
        """小文字のセクション名は読み込んだ時点でエラーになることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[files]\nINPUT = x\n", encoding="utf-8")
        with pytest.raises(ConfigError) as exc:
            Config(ini)
        # 直し方が分かるよう、書き換え後の名前まで出すこと
        assert "[files] → [FILES]" in str(exc.value)

    def test_lowercase_key_raises(self, tmp_path):
        """小文字のキー名は読み込んだ時点でエラーになることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\ninput = x\n", encoding="utf-8")
        with pytest.raises(ConfigError) as exc:
            Config(ini)
        assert "input → INPUT" in str(exc.value)

    def test_multiple_sections(self, tmp_path):
        """複数セクションをそれぞれ読み込めることを確認する。

        ``FOLDER`` はキー名だけだと「置き場所」なので ``Path`` になる
        （``TestConfigPathKeyConversion`` で確かめる）。
        """
        ini = tmp_path / "config.ini"
        ini.write_text(
            "[SERVICE]\nUSERNAME = user@example.com\n\n[REPORT]\nFOLDER = output\n",
            encoding="utf-8",
        )
        config = Config(ini)
        assert config.SERVICE.USERNAME == "user@example.com"
        assert (tmp_path / "output").resolve() == config.REPORT.FOLDER

    def test_default_path_is_project_dir(self, tmp_path, monkeypatch):
        """パス省略時に**プロジェクトのフォルダ**（main.py の場所）の config.ini を読む。

        社内 RPA 基盤は C:\\ など別の場所をカレントにして
        `python <絶対パス>\\main.py` と呼ぶ。カレント基準にすると
        C:\\config.ini を探しに行ってしまうので、実行したスクリプトの場所を見る。
        """
        # カレントは別の場所に置いたまま、スクリプトの場所だけ tmp_path にする
        other = tmp_path / "別のカレント"
        other.mkdir()
        monkeypatch.chdir(other)
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
        (tmp_path / "config.ini").write_text("[S]\nK = v\n", encoding="utf-8")

        config = Config()
        assert config.S.K == "v"

    def test_reads_bom_utf8(self, tmp_path):
        """BOM 付き UTF-8 の config.ini も読めることを確認する。

        （メモ帳や PowerShell で保存すると BOM 付きになるため。
        BOM を素通しすると1つ目のセクションが MissingSectionHeaderError になる）
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nK = 日本語\n", encoding="utf-8-sig")
        assert Config(ini).S.K == "日本語"

    def test_reads_percent_sign_without_interpolation(self, tmp_path):
        """単独の % を含む設定値をそのまま読める。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nURL = https://example.test/a%20b\n", encoding="utf-8")
        assert Config(ini).S.URL == "https://example.test/a%20b"


class TestConfigMapping:
    """``[*_MAPPING]`` も普通のセクションとして読む。"""

    def test_mapping_section_rejects_non_uppercase_keys(self, tmp_path):
        """``[TRANSFER_MAPPING]`` の小文字のキーも、大文字ルールの ``ConfigError`` になる。"""
        ini = tmp_path / "config.ini"
        ini.write_text(
            "[TRANSFER_MAPPING]\nname = 氏名\n",
            encoding="utf-8",
        )

        with pytest.raises(ConfigError) as exc:
            Config(ini)
        message = str(exc.value)
        assert "name" in message
        assert "[TRANSFER_MAPPING]" in message


class TestConfigBoolConversion:
    """bool 変換のテスト。"""

    def test_true_string_becomes_true(self, tmp_path):
        """'true' が bool の True に変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nFLAG = true\n", encoding="utf-8")
        assert Config(ini).S.FLAG is True

    def test_false_string_becomes_false(self, tmp_path):
        """'false' が bool の False に変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nFLAG = false\n", encoding="utf-8")
        assert Config(ini).S.FLAG is False

    def test_uppercase_true_becomes_true(self, tmp_path):
        """'True' / 'TRUE' など大文字混じりも変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nFLAG = True\n", encoding="utf-8")
        assert Config(ini).S.FLAG is True

    @pytest.mark.parametrize("value", ["yes", "no", "on", "off"])
    def test_boolean_like_values_stay_string(self, tmp_path, value):
        """true / false 以外の yes / no / on / off は変換せず文字列のままを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text(f"[S]\nFLAG = {value}\n", encoding="utf-8")
        assert value == Config(ini).S.FLAG


class TestConfigTypeConversion:
    """int / float / Path 自動変換のテスト。"""

    def test_integer_value_becomes_int(self, tmp_path):
        """整数値が int に変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nCOUNT = 10\n", encoding="utf-8")
        assert Config(ini).S.COUNT == 10
        assert isinstance(Config(ini).S.COUNT, int)

    def test_float_value_becomes_float(self, tmp_path):
        """小数値が float に変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nRATIO = 1.5\n", encoding="utf-8")
        assert Config(ini).S.RATIO == 1.5
        assert isinstance(Config(ini).S.RATIO, float)

    def test_windows_absolute_path_becomes_path(self, tmp_path):
        """Windows 絶対パス（C:\\）が Path に変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nFOLDER = C:\\work\\input\n", encoding="utf-8")
        assert Path("C:\\work\\input") == Config(ini).S.FOLDER

    def test_unc_path_becomes_path(self, tmp_path):
        """UNC パス（\\\\server\\...）が Path に変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nFOLDER = \\\\nas\\reports\n", encoding="utf-8")
        assert isinstance(Config(ini).S.FOLDER, Path)

    def test_plain_string_stays_string(self, tmp_path):
        """数値・パスでない文字列はそのまま str で返ることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nNAME = T_data\n", encoding="utf-8")
        assert Config(ini).S.NAME == "T_data"
        assert isinstance(Config(ini).S.NAME, str)

    def test_relative_path_with_forward_slash_becomes_path(self, tmp_path):
        """``./data`` のような相対パス（forward slash）が ``Path`` に変換されることを確認する。

        防いでいる事故: 現状では ``config.FILES.INPUT_FOLDER / name`` の ``/`` で
        ``TypeError`` になるため、業務コード側で ``str(config.FILES.INPUT_FOLDER)``
        に直している。 config.ini 側で ``./input`` と書けば最初から ``Path`` で
        返るので、 ``config.FILES.INPUT_FOLDER / "data.csv"`` がそのまま動く。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nINPUT = ./data\n", encoding="utf-8")

        result = Config(ini).S.INPUT

        assert isinstance(result, Path)
        assert result == (ini.parent / "data").resolve()

    def test_relative_path_with_backslash_becomes_path(self, tmp_path):
        """``.\\data`` のような相対パス（backslash）も ``Path`` に変換されることを確認する。

        Windows の人は ``.\\input`` と書くほうが多い。 forward slash と同じ扱いで
        config.ini の親ディレクトリ基準の絶対 ``Path`` に解決する。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nINPUT = .\\data\n", encoding="utf-8")

        result = Config(ini).S.INPUT

        assert isinstance(result, Path)
        assert result == (ini.parent / "data").resolve()

    def test_relative_path_with_subdir_becomes_path(self, tmp_path):
        """サブディレクトリを含む相対パス（``./input/subfolder``）も ``Path`` 化される。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nINPUT = ./input/subfolder\n", encoding="utf-8")

        result = Config(ini).S.INPUT

        assert isinstance(result, Path)
        assert result == (ini.parent / "input" / "subfolder").resolve()

    def test_relative_path_parent_dir_becomes_path(self, tmp_path):
        """``..\\sibling``（親ディレクトリ参照）も ``Path`` 化される。

        config.ini の親を基準に解決される。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nINPUT = ..\\sibling\n", encoding="utf-8")

        result = Config(ini).S.INPUT

        assert isinstance(result, Path)
        assert result == (ini.parent.parent / "sibling").resolve()

    def test_plain_string_without_separator_stays_string(self, tmp_path):
        """``T_data`` のような区切りなしの文字列は ``Path`` 化されず ``str`` のまま。

        既存テスト ``test_plain_string_stays_string`` と同じ性質を保つための回帰テスト。
        ``/`` も ``\\`` も含まない値は ``str`` のまま返るので、業務で ID や
        区分コードとして書いた値が意図せず ``Path`` にならない。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nNAME = T_data\n", encoding="utf-8")

        result = Config(ini).S.NAME

        assert isinstance(result, str)
        assert result == "T_data"

    def test_relative_path_resolved_against_config_ini_parent(self, tmp_path):
        """config.ini の親を基準に相対パスが解決される。

        ``./input`` と書けば ``<tmp_path> / input`` に解決される。 実行時の
        カレントディレクトリに左右されないことが重要（社内 RPA 基盤は
        ``C:\\`` から起動する）。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nINPUT = ./input\n", encoding="utf-8")
        config = Config(ini)

        assert (tmp_path / "input").resolve() == config.S.INPUT
        # 兄弟フォルダを直接指定しても config.ini の親を基準に解決される
        assert config.S.INPUT.parent == tmp_path.resolve()

    @pytest.mark.parametrize("value", ["007", "0521234567", "-007"])
    def test_leading_zero_stays_string(self, tmp_path, value):
        """先頭ゼロの数字（社員番号・電話番号）は桁落ちを避けて文字列のままを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text(f"[S]\nCODE = {value}\n", encoding="utf-8")
        assert value == Config(ini).S.CODE

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
    def test_nan_inf_stay_string(self, tmp_path, value):
        """nan / inf は float() が受理してしまうが、設定値としては文字列で返す。"""
        ini = tmp_path / "config.ini"
        ini.write_text(f"[S]\nX = {value}\n", encoding="utf-8")
        assert value == Config(ini).S.X


class TestConfigPathKeyConversion:
    """キー名の末尾が ``_FOLDER`` / ``_PATH`` の値を ``Path`` にする変換のテスト。

    防いでいる事故: ``INPUT_FOLDER = input`` が ``str`` のままだと
    ``config.FILES.INPUT_FOLDER / "data.csv"`` の ``/`` で ``TypeError`` になり、
    初学者は ``./input`` と書かないと動かないことを知らずに詰まる。
    """

    def test_folder_key_without_separator_becomes_path(self, tmp_path):
        """``INPUT_FOLDER = input`` は config.ini の親基準の絶対 ``Path`` になる。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nINPUT_FOLDER = input\n", encoding="utf-8")

        result = Config(ini).FILES.INPUT_FOLDER

        assert isinstance(result, Path)
        assert result == (tmp_path / "input").resolve()

    def test_path_key_with_file_name_becomes_path(self, tmp_path):
        """``REPORT_PATH = out.xlsx`` も ``Path`` になる。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[REPORT]\nREPORT_PATH = out.xlsx\n", encoding="utf-8")

        result = Config(ini).REPORT.REPORT_PATH

        assert isinstance(result, Path)
        assert result == (tmp_path / "out.xlsx").resolve()

    def test_key_without_folder_or_path_suffix_stays_string(self, tmp_path):
        """``NAME = input`` はキー名が置き場所ではないので ``str`` のまま。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nNAME = input\n", encoding="utf-8")

        result = Config(ini).S.NAME

        assert isinstance(result, str)
        assert result == "input"

    def test_url_stays_string_even_for_path_key(self, tmp_path):
        """``BASE_PATH = https://example.test/a`` は ``str`` のまま。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nBASE_PATH = https://example.test/a\n", encoding="utf-8")

        result = Config(ini).S.BASE_PATH

        assert isinstance(result, str)
        assert result == "https://example.test/a"

    def test_empty_folder_value_stays_empty_string(self, tmp_path):
        """空の値は今までどおり ``""``。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nOUTPUT_FOLDER =\n", encoding="utf-8")

        result = Config(ini).FILES.OUTPUT_FOLDER

        assert result == ""
        assert isinstance(result, str)

    def test_numeric_folder_value_becomes_path(self, tmp_path):
        """``OUTPUT_FOLDER = 2026`` は int ではなく ``Path`` になる。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nOUTPUT_FOLDER = 2026\n", encoding="utf-8")

        result = Config(ini).FILES.OUTPUT_FOLDER

        assert isinstance(result, Path)
        assert result == (tmp_path / "2026").resolve()

    def test_stub_type_is_path_for_folder_key(self, tmp_path):
        """補完用スタブの型も ``Path`` になる（実行時と揃える）。"""
        from comken.core.config.stubs import generate_stub

        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nINPUT_FOLDER = input\n", encoding="utf-8")

        text = generate_stub(ini, tmp_path / "config.pyi").read_text(encoding="utf-8")

        assert "    INPUT_FOLDER: Path" in text


class TestConfigQuotedValue:
    """引用符で囲んだ値の読み取りのテスト。

    Windows の「パスのコピー」は ``"C:\\作業\\data.csv"`` のように引用符付きで
    貼り付けられる。引用符のまま型変換すると ``<config.ini のフォルダ>/"C:/作業/data.csv"``
    という存在しないパスになり、静かに進むだけだった。
    """

    def test_quoted_windows_path_becomes_path(self, tmp_path):
        """引用符を外したうえで Path に変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text('[S]\nFOLDER = "C:\\work\\input"\n', encoding="utf-8")

        result = Config(ini).S.FOLDER

        assert isinstance(result, Path)
        assert result == Path("C:\\work\\input")

    def test_quoted_relative_path_resolves_against_config_folder(self, tmp_path):
        """引用符の付いた相対パスも config.ini の親を基準に解決される。"""
        ini = tmp_path / "config.ini"
        ini.write_text('[S]\nINPUT = "./input"\n', encoding="utf-8")

        result = Config(ini).S.INPUT

        assert isinstance(result, Path)
        assert result == (tmp_path / "input").resolve()

    def test_quoted_number_and_bool_are_converted(self, tmp_path):
        """引用符を外したあとはいつもの変換（数値・真偽値）に入る。"""
        ini = tmp_path / "config.ini"
        ini.write_text('[S]\nCOUNT = "10"\nFLAG = "true"\n', encoding="utf-8")

        config = Config(ini)

        assert config.S.COUNT == 10
        assert config.S.FLAG is True

    def test_unpaired_quote_stays_string(self, tmp_path):
        """引用符が対になっていない値はそのまま文字列で返す（外さない）。"""
        ini = tmp_path / "config.ini"
        ini.write_text('[S]\nNAME = "T_data\nCOUNT = "10"\n', encoding="utf-8")

        config = Config(ini)

        assert config.S.NAME == '"T_data'
        # 引用符が対になっている値だけは外す
        assert config.S.COUNT == 10


class TestConfigStrftimeFormat:
    """strftime 書式が誤って Path に変換されないことの確認。"""

    def test_strftime_with_slashes_stays_string(self, tmp_path):
        """``%Y/%m/%d`` のような strftime 書式は Path にせず文字列のまま返す。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FMT]\nDATE = %Y/%m/%d\n", encoding="utf-8")
        value = Config(ini).FMT.DATE
        assert value == "%Y/%m/%d"
        assert isinstance(value, str)

    def test_strftime_with_dashes_stays_string(self, tmp_path):
        """``%Y-%m-%d`` のような strftime 書式は Path にせず文字列のまま返す。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FMT]\nDATE = %Y-%m-%d\n", encoding="utf-8")
        value = Config(ini).FMT.DATE
        assert value == "%Y-%m-%d"
        assert isinstance(value, str)

    def test_strftime_compact_with_underscore_stays_string(self, tmp_path):
        """``%Y%m%d_%H%M%S`` のような strftime 書式は Path にせず文字列のまま返す。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FMT]\nSTAMP = %Y%m%d_%H%M%S\n", encoding="utf-8")
        value = Config(ini).FMT.STAMP
        assert value == "%Y%m%d_%H%M%S"
        assert isinstance(value, str)

    def test_percent_followed_by_non_alpha_is_still_a_path(self, tmp_path):
        """``%`` の後が英字でない値はパス判定を続ける。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FMT]\nLABEL = 100%/年\n", encoding="utf-8")
        value = Config(ini).FMT.LABEL
        assert isinstance(value, Path)
        # 相対パスは config.ini の親ディレクトリを基準に resolve される
        assert value == (tmp_path / "100%/年").resolve()


class TestConfigMissingSection:
    def test_missing_section_raises_config_error(self, tmp_path):
        """未定義セクションへのアクセスは素の AttributeError ではなく ConfigError になる。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nK = v\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigError, match="セクションがありません"):
            _ = config.NOPE

    def test_missing_section_lists_the_file_read(self, tmp_path):
        """未定義セクションのエラーに「読んだ config.ini のパス」を含める。

        防いでいるバグ: 2026-08-18 に「プロジェクト基準」に変えた後、利用者が
        見ている config.ini と違うファイルを読んでいると、原因の切り分けが
        つかなくなる（例: `python src/run.py` で起動すると src/ 配下を
        探しに行く）。パスを出しておけば「読んだのはこのファイル」とすぐ分かる。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[REPORT]\nK = v\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigError) as exc:
            _ = config.FILES
        assert str(ini.resolve()) in str(exc.value)

    def test_missing_section_suggests_close_name(self, tmp_path):
        """タイポ（FILES / FILE のような 1 文字違い）に「もしかして」で候補を出す。

        防いでいる事故: セクション名を 1 文字タイポすると「セクションがありません」
        とだけ出て、近い名前が既存セクション一覧に並んでいても気付けない。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[RUN]\nK = 1\n[FILE]\nK = 2\n[REPORT]\nK = 3\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigError) as exc:
            _ = config.FILES
        message = str(exc.value)
        assert "もしかして: [FILE]" in message

    def test_missing_section_suggests_transposed_name(self, tmp_path):
        """隣り合う 2 文字の入れ替わりも 1 回の編集として候補に出す。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FILSE]\nK = 1\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigError) as exc:
            _ = config.FILES
        assert "もしかして: [FILSE]" in str(exc.value)

    def test_missing_section_suggests_japanese_close_name(self, tmp_path):
        """日本語セクション名でも近い候補を出す（``月次集計`` ↔ ``月次集計L``）。

        防いでいる事故: difflib は ASCII でも日本語でも動くが、誤って
        日本語だけカットオフが厳しくなっている実装にされることがある。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[月次集計L]\n年度 = 2026\n[RUN]\nK = v\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigError) as exc:
            _ = config.月次集計
        assert "もしかして: [月次集計L]" in str(exc.value)

    def test_missing_section_no_suggestion_line_when_no_close_match(self, tmp_path):
        """近い名前が無いときは「もしかして」の行を出さない（誤誘導しない）。

        防いでいる事故: 候補が無いのに「もしかして: []」のような空行を
        出してしまうと、利用者は「候補が無いのか、表示バグなのか」が
        判別できない。候補が無ければ行ごと出さない。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[RUN]\nK = v\n[REPORT]\nK = v\n[BROWSER]\nK = v\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigError) as exc:
            _ = config.FILES
        message = str(exc.value)
        assert "もしかして" not in message


class TestConfigMissingKey:
    """セクション内のキー名のタイポを ``ConfigKeyNotFoundError`` で案内する。

    旧来は ``SimpleNamespace`` の素の ``AttributeError`` だったが、原因の
    切り分けがつかないので、 ``ConfigError`` と同じ形式で「読んだファイル」と
    「もしかして」を添える。
    """

    def test_missing_key_raises_config_error(self, tmp_path):
        """未定義キーへのアクセスは ``AttributeError`` ではなく comken 例外になる。

        ``hasattr(namespace, key)`` が従来どおり False を返せるように
        ``AttributeError`` も多重継承している。
        """
        from comken.exceptions import ConfigKeyNotFoundError

        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nOUTPUT_FOLDER = C:\\work\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigKeyNotFoundError) as exc:
            _ = config.FILES.OUTPUT_FOLER
        # セクション名・キー名・ファイルパスが読める形で出ている
        assert "[FILES]" in str(exc.value)
        assert "OUTPUT_FOLER" in str(exc.value)
        assert str(ini.resolve()) in str(exc.value)
        # AttributeError でもあるので hasattr() は False を返す
        assert hasattr(config.FILES, "OUTPUT_FOLER") is False

    def test_missing_key_suggests_close_name(self, tmp_path):
        """キー名の 1 文字違いに「もしかして」で候補を出す。"""
        from comken.exceptions import ConfigKeyNotFoundError

        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nOUTPUT_FOLDER = C:\\work\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigKeyNotFoundError) as exc:
            _ = config.FILES.OUTPUT_FOLER
        assert "もしかして: OUTPUT_FOLDER" in str(exc.value)

    def test_missing_key_rejects_distance_three_name(self, tmp_path):
        """距離3の INPUT_FOLDER は候補にせず OUTPUT_FOLDER だけを示す。

        防いでいる事故: difflib の類似比率は文字列長に依存するため、
        OUTPUT_FOLER に対して INPUT_FOLDER と OUTPUT_FOLDER を両方拾う。
        """
        from comken.exceptions import ConfigKeyNotFoundError

        ini = tmp_path / "config.ini"
        ini.write_text(
            "[FILES]\nINPUT_FOLDER = C:\\in\nOUTPUT_FOLDER = C:\\out\n",
            encoding="utf-8",
        )
        config = Config(ini)
        with pytest.raises(ConfigKeyNotFoundError) as exc:
            _ = config.FILES.OUTPUT_FOLER
        message = str(exc.value)
        suggestion_lines = [line for line in message.splitlines() if line.startswith("もしかして:")]
        assert suggestion_lines == ["もしかして: OUTPUT_FOLDER"]

    def test_missing_key_no_suggestion_when_no_close_match(self, tmp_path):
        """近いキー名が無いときは「もしかして」の行を出さない。"""
        from comken.exceptions import ConfigKeyNotFoundError

        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nINPUT_CSV = x\n", encoding="utf-8")
        config = Config(ini)
        with pytest.raises(ConfigKeyNotFoundError) as exc:
            _ = config.FILES.OUTPUT_FOLDER
        assert "もしかして" not in str(exc.value)


class TestConfigSectionWhitespace:
    """config.ini のセクション名・キー名に前後の空白が混じっても読めるか。

    非エンジニアが手で編集すると `[FILES ]` や ` DRY_RUN ` を書きうるところを、
    落とす前に「セクションがありません」「キーが見つかりません」になると、
    一致しているように見える設定でエラーになる。空白を落として照合する。
    """

    @pytest.mark.parametrize(
        "header",
        ["[FILES ]", "[ FILES]", "[FILES　]", "[　FILES]", "[FILES 　]"],
    )
    def test_section_with_whitespace_is_readable(self, tmp_path, header):
        """前後に空白（全角・半角・混在）があっても config.FILES で読める。

        防いでいるバグ: 報告「`[FILES]` は config.ini にあるのに無いと言われる」は
        実際には `[FILES ]` と末尾に空白が入っていた。書式エラーの種類を
        ユーザーが見分けられないため、空白を黙って落として通す。
        """
        ini = tmp_path / "config.ini"
        ini.write_text(f"{header}\nOUTPUT_FOLDER = C:\\work\n", encoding="utf-8")

        config = Config(ini)

        assert Path("C:\\work") == config.FILES.OUTPUT_FOLDER

    @pytest.mark.parametrize(
        "key",
        ["OUTPUT_FOLDER ", " OUTPUT_FOLDER", "OUTPUT_FOLDER　", "　OUTPUT_FOLDER"],
    )
    def test_key_with_whitespace_is_readable(self, tmp_path, key):
        """キー名の前後に空白（全角・半角）があっても config.FILES.KEY で読める。"""
        ini = tmp_path / "config.ini"
        ini.write_text(f"[FILES]\n{key} = C:\\work\n", encoding="utf-8")

        config = Config(ini)

        assert Path("C:\\work") == config.FILES.OUTPUT_FOLDER

    def test_value_is_not_double_stripped(self, tmp_path):
        """値の前後空白は configparser が処理済みなので、二重に落とさない。

        防いでいるバグ: 値 `  C:\\work  ` の内側空白（意図的なもの）までは
        落とさない。値のトリムは configparser 側に任せる。
        """
        ini = tmp_path / "config.ini"
        # 設定値自体は configparser が前後トリムするので、ここではトリム済みの値を書き、
        # 値が壊れていないこと（= "C:\\work"）を確認する。
        ini.write_text("[FILES]\nNAME = C:\\work\n", encoding="utf-8")

        config = Config(ini)

        assert Path("C:\\work") == config.FILES.NAME

    def test_duplicate_section_after_stripping_warns(self, tmp_path, caplog):
        """`[FILES]` と `[FILES ]` のように、空白を落としたら衝突する場合は黙って捨てない。

        防いでいるバグ: どっちか片方を黙って採用すると、利用者は
        「書かれているとおりに読まれているか」を疑わざるを得なくなる。
        少なくとも WARNING を出して、警告ログから原因が追えるようにする。
        """
        ini = tmp_path / "config.ini"
        ini.write_text(
            "[FILES]\nFIRST = value1\n\n[FILES ]\nSECOND = value2\n",
            encoding="utf-8",
        )

        with caplog.at_level(logging.WARNING, logger="comken.core.config"):
            config = Config(ini)

        # 片方は生きているので FILES セクションは読める
        assert hasattr(config, "FILES")
        # 衝突が起きたことが WARNING で分かる
        assert any(
            "FILES" in record.getMessage() and record.levelno == logging.WARNING
            for record in caplog.records
        )


class TestConfigMethodNameTypo:
    """`Config(path).save()` のような、メソッド名の取り違えを検出して案内する。"""

    def test_lowercase_typo_raises_attribute_error(self, tmp_path):
        """小文字始まり（=セクション名ではあり得ない名前）は ConfigError ではない。

        `Config(path).save()` のように存在しないメソッドを呼ぶと、
        `save` がセクション名として解釈され「[save] セクションがありません」という
        的外れなエラーになる。`__getattr__` が何でも拾うための罠。
        AttributeError にして、「セクションの話ではない」と気付けるようにする。
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nK = v\n", encoding="utf-8")
        config = Config(ini)

        # Config のメソッドでもセクション名でもない名前は AttributeError になる
        # （ConfigError ではない = セクション名として解釈されない）
        with pytest.raises(AttributeError):
            _ = config.read  # Config には存在しない小文字名を attribute として引いた

    def test_unknown_lowercase_name_mentions_section_is_uppercase(self, tmp_path):
        """未知の小文字名には「セクションは大文字」と書いて、方向を教える。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[FILES]\nK = v\n", encoding="utf-8")
        config = Config(ini)

        with pytest.raises(AttributeError, match="大文字"):
            _ = config.something_custom


class TestConfigCreatedFromExample:
    """config.ini が無いときの example からの作成のテスト。"""

    def test_creates_config_ini_from_example(self, tmp_path):
        """example があれば config.ini を作ることを確認する。"""
        example = tmp_path / "config.ini.example"
        example.write_text("[FILES]\nINPUT = x\n", encoding="utf-8")
        ini = tmp_path / "config.ini"

        with pytest.raises(ConfigError):
            Config(ini)

        assert ini.is_file()
        assert ini.read_text(encoding="utf-8") == example.read_text(encoding="utf-8")

    def test_stops_instead_of_running_with_example_values(self, tmp_path):
        """作っただけで止め、確認を促すことを確認する。"""
        (tmp_path / "config.ini.example").write_text("[FILES]\nINPUT = x\n", encoding="utf-8")
        with pytest.raises(ConfigError) as exc:
            Config(tmp_path / "config.ini")
        assert "もう一度実行" in str(exc.value)

    def test_second_run_reads_the_created_file(self, tmp_path):
        """2回目は作られた config.ini を読めることを確認する。"""
        (tmp_path / "config.ini.example").write_text("[FILES]\nINPUT = x\n", encoding="utf-8")
        ini = tmp_path / "config.ini"
        with pytest.raises(ConfigError):
            Config(ini)
        assert Config(ini).FILES.INPUT == "x"

    def test_missing_example_keeps_file_not_found_error(self, tmp_path):
        """example も無ければ従来どおり「見つかりません」になることを確認する。"""
        with pytest.raises(ComkenError, match="見つかりません"):
            Config(tmp_path / "config.ini")


class TestConfigListConversion:
    """[a, b, c] 記法の自動変換のテスト。"""

    def test_comma_separated(self, tmp_path):
        """[a, b, c] が自動でリストに変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nITEMS = [a, b, c]\n", encoding="utf-8")
        assert Config(ini).S.ITEMS == ["a", "b", "c"]

    def test_japanese_values(self, tmp_path):
        """日本語の値も変換されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nSHEETS = [支店A, 支店B, 集計]\n", encoding="utf-8")
        assert Config(ini).S.SHEETS == ["支店A", "支店B", "集計"]

    def test_single_item_is_still_list(self, tmp_path):
        """1要素でもリストになることを確認する（カンマ自動判定では実現できない要件）。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nSHEETS = [支店A]\n", encoding="utf-8")
        assert Config(ini).S.SHEETS == ["支店A"]

    def test_empty_values_excluded(self, tmp_path):
        """空文字列はリストから除外されることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nITEMS = [a, , b]\n", encoding="utf-8")
        assert Config(ini).S.ITEMS == ["a", "b"]

    def test_newline_separated(self, tmp_path):
        """改行区切りの複数行リストも変換されることを確認する。

        config.ini で複数行値を書く場合は、2行目以降を字下げ（スペースまたはタブ）する。

        [REPORT]
        TARGET_SHEETS = [支店A
            支店B
            集計]
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nITEMS = [a\n\tb\n\tc]\n", encoding="utf-8")
        assert Config(ini).S.ITEMS == ["a", "b", "c"]

    def test_empty_list(self, tmp_path):
        """[] は空リストになることを確認する。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nITEMS = []\n", encoding="utf-8")
        assert Config(ini).S.ITEMS == []

    def test_comma_without_brackets_stays_string(self, tmp_path):
        """[] なしのカンマ入り文字列は変換されないことを確認する（SOQL 等の誤変換防止）。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nQUERY = SELECT Id, Name FROM Account\n", encoding="utf-8")
        assert Config(ini).S.QUERY == "SELECT Id, Name FROM Account"


class TestModuleSingleton:
    """`from comken import config` の遅延シングルトンのテスト。

    `__getattr__` 経由で `Config()` を生成してセクションへアクセスする。
    `_singleton` のような専用 global 変数は持たない（__getattr__ がその都度
    `Config()` を呼ぶ設計）。
    """

    def test_lazy_default_reads_project_dir(self, tmp_path, monkeypatch):
        """初回アクセス時にプロジェクトの config.ini を読む。"""
        import comken.core.config as config_mod

        other = tmp_path / "別のカレント"
        other.mkdir()
        (tmp_path / "config.ini").write_text("[REPORT]\nMAX = 5\n", encoding="utf-8")
        monkeypatch.chdir(other)
        monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])

        assert config_mod.REPORT.MAX == 5

    def test_unknown_lowercase_attr_raises(self):
        """大文字でない未知の属性は通常の AttributeError（config.ini を読みに行かない）。"""
        import comken.core.config as config_mod

        with pytest.raises(AttributeError):
            _ = config_mod.nonexistent


class TestGenerateStub:
    """generate_stub（エディタ補完用スタブ生成）のテスト。"""

    @pytest.fixture
    def ini(self, tmp_path):
        path = tmp_path / "config.ini"
        path.write_text(
            "[BROWSER]\nWAIT_SECONDS = 10\nHEADLESS = false\n"
            "[FILES]\nINPUT_FOLDER = C:\\work\\input\nRATIO = 1.5\n"
            "[REPORT]\nSHEETS = [a, b]\nNAME = T_data\n",
            encoding="utf-8",
        )
        return path

    def test_generates_typed_sections(self, ini, tmp_path):
        """セクションごとのクラスと型注釈が生成されることを確認する。"""
        from comken.core.config.stubs import generate_stub

        out = generate_stub(ini, tmp_path / "config.pyi")
        text = out.read_text(encoding="utf-8")

        assert "class _BROWSER:" in text
        assert "    WAIT_SECONDS: int" in text
        assert "    HEADLESS: bool" in text
        assert "    INPUT_FOLDER: Path" in text
        assert "    RATIO: float" in text
        assert "    SHEETS: list[str]" in text
        assert "    NAME: str" in text

    def test_config_class_references_sections(self, ini, tmp_path):
        """Config クラスが各セクションクラスを属性に持つことを確認する。"""
        from comken.core.config.stubs import generate_stub

        text = generate_stub(ini, tmp_path / "config.pyi").read_text(encoding="utf-8")

        assert "class Config:" in text
        assert "    BROWSER: _BROWSER" in text
        assert "config: Config" in text

    def test_default_output_is_src_config_pyi(self, ini, tmp_path):
        """src/config.py があるプロジェクトでは src/config.pyi に出力されることを確認する。

        出力先は config.ini の場所基準なので、どこから実行しても同じ場所に生成される。
        """
        from comken.core.config.stubs import generate_stub

        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "config.py").write_text(
            "from comken.core.config import Config\nCONFIG = Config()\n", encoding="utf-8"
        )

        out = generate_stub(ini)

        assert out == tmp_path / "src" / "config.pyi"
        assert out.exists()

    def test_no_src_generates_typings(self, ini, tmp_path, monkeypatch):
        """src/config.py がない場合は typings/comken/core/ にスタブ一式が生成される。

        from comken import config 方式（src/config.py なし）でも補完が効くように、
        Pylance の typings 上書き用スタブ（comken/core/config.pyi + __init__.pyi）を作る。
        """
        from comken.core.config.stubs import generate_stub

        monkeypatch.chdir(tmp_path)
        out = generate_stub(ini)

        assert out == tmp_path / "typings" / "comken" / "core" / "config.pyi"
        assert out.exists()
        assert (tmp_path / "typings" / "comken" / "__init__.pyi").exists()
        # config.pyi は module レベルにセクションを持つ（from comken.core.config 用）
        text = out.read_text(encoding="utf-8")
        assert "BROWSER: _BROWSER" in text
        # __init__.pyi は公開 API と config の属性型を直接宣言する
        init_text = (tmp_path / "typings" / "comken" / "__init__.pyi").read_text(encoding="utf-8")
        assert "dry_run as dry_run" in init_text
        # comken.__all__ の名前はすべてスタブに出る（モジュール型の comken_logger も含む）。
        # 抜けると、生成プロジェクトの ``from comken import comken_logger`` が型検査で落ちる
        import comken

        missing = [name for name in comken.__all__ if name not in init_text]
        assert not missing, f"__init__.pyi に無い公開名: {missing}"
        # is_debug / is_dry_run は facade から外れたため、スタブにも出ないことを確認
        assert "is_debug" not in init_text
        assert "is_dry_run" not in init_text
        assert "BROWSER: _BROWSER" in init_text
        assert "config: _ConfigFacade" in init_text

    def test_missing_ini_raises(self, tmp_path):
        """config.ini がない場合は ComkenError になることを確認する。"""
        from comken.core.config.stubs import generate_stub

        with pytest.raises(ComkenError):
            generate_stub(tmp_path / "config.ini", tmp_path / "config.pyi")

    def test_stub_is_valid_python(self, ini, tmp_path):
        """生成されたスタブが Python として構文エラーにならないことを確認する。"""
        import ast

        from comken.core.config.stubs import generate_stub

        text = generate_stub(ini, tmp_path / "config.pyi").read_text(encoding="utf-8")
        ast.parse(text)  # 構文エラーなら例外になる

    def test_package_init_stub_is_self_contained(self, ini, tmp_path, monkeypatch):
        """typings/comken/__init__.pyi はそれ自身で完結していること（型名が import 済み）。

        防いでいるバグ: スタブ生成で Path を書きながら import を忘れると、
        pyright / Pylance が Path を `Unknown` と判定して補完が静かに落ちる。
        bool や str は組み込みなので解決してしまい、Path 型のキーがないと
        このバグは表面化しない（だから INPUT_FOLDER = C:\\work\\input を含む
        ini フィクスチャを材料に使う）。
        """
        from comken.core.config.stubs import generate_stub

        monkeypatch.chdir(tmp_path)
        generate_stub(ini)
        init_text = (tmp_path / "typings" / "comken" / "__init__.pyi").read_text(encoding="utf-8")

        # INPUT_FOLDER: Path は fixture で Path 型になる前提。
        # バグがあれば下の assert で "Path" が missing として拾われる
        assert "INPUT_FOLDER: Path" in init_text, (
            "このテストは Path 型のキーを含む config.ini を前提とする"
        )
        _assert_stub_self_contained(init_text)

    def test_class_stub_is_self_contained(self, ini, tmp_path):
        """src/config.pyi（class スタブ）も型名が import 済みであること。

        `__init__.pyi` と同じ抜けが class スタブでも起きていないか確かめる回帰テスト。
        """
        from comken.core.config.stubs import generate_stub

        text = generate_stub(ini, tmp_path / "config.pyi").read_text(encoding="utf-8")
        _assert_stub_self_contained(text)

    def test_class_stub_omits_unused_any_import(self, ini):
        """class スタブ（src/config.pyi）は ``Any`` を使わないので import も出さない。

        ``Any`` を使うのは module スタブの ``__getattr__ -> Any`` だけなので、
        class スタブ側に ``from typing import Any`` が残ると、使われない
        import が生成物に残る。
        """
        import configparser

        from comken.core.config.base import build_section_map
        from comken.core.config.stubs import _build_stub_content

        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(ini, encoding="utf-8")
        text = _build_stub_content(cfg, build_section_map(cfg), ini.parent)

        assert "from typing import Any" not in text
        assert "-> Any" not in text

    def test_module_stub_keeps_any_import_for_getattr(self, ini):
        """module スタブ（typings/comken/core/config.pyi）は ``__getattr__`` の
        戻り値 ``Any`` のために ``from typing import Any`` を残す。
        """
        import configparser

        from comken.core.config.base import build_section_map
        from comken.core.config.stubs import _build_module_stub_content

        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(ini, encoding="utf-8")
        text = _build_module_stub_content(cfg, build_section_map(cfg), ini.parent)

        assert "from typing import Any\n" in text
        assert "def __getattr__" in text
        assert "-> Any" in text


class TestAutoStub:
    """Config() 実行時のスタブ自動更新のテスト。

    ``Config(path)`` は **同じパスにつきプロセス内で 1 回だけ** ``update_stub()`` を
    走らせる（``functools.lru_cache`` で構築結果を共有するため）。 同一プロセス内では
    2 度目の ``Config(ini)`` でスタブが再生成されない。 別プロセス（＝実際の使い方）
    では新しい ``Config()`` 構築が走るので、 config.ini を書き換えると次の実行で
    スタブも追随する。 この前提に沿ったテストは ``reset_cached_config()`` で
    キャッシュを破棄してから ``Config(ini)`` を呼ぶ形になっている。
    """

    @pytest.fixture
    def project(self, tmp_path):
        """src/config.py がある最小プロジェクトを作って (ini, stub) を返す。"""
        ini = tmp_path / "config.ini"
        ini.write_text("[REPORT]\nCOUNT = 10\n", encoding="utf-8")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "config.py").write_text(
            "from comken.core.config import Config\nCONFIG = Config()\n", encoding="utf-8"
        )
        return ini, tmp_path / "src" / "config.pyi"

    def test_config_creates_stub_automatically(self, project):
        """Config() を呼ぶだけでスタブが生成されることを確認する。"""
        ini, stub = project

        Config(ini)

        assert stub.exists()
        assert "COUNT: int" in stub.read_text(encoding="utf-8")

    def test_stub_updated_when_ini_changes(self, project):
        """config.ini を変更して**別プロセスで再実行**するとスタブに反映されることを確認する。

        同一プロセス内では ``Config(path)`` がキャッシュ済みのインスタンスを返すため、
        ``config.ini`` を書き換えても同じパスなら再構築されずスタブも更新されない
        （これは意図した挙動。 14万回の属性アクセスに対する ``update_stub`` の再実行を
        避けるため）。 実務では「config.ini を直す → ツールを動かす」は別プロセスなので、
        キャッシュは効かずスタブは更新される。 ここでその挙動を再現するため、
        2 回目の ``Config(ini)`` の前に ``reset_cached_config()`` でキャッシュを破棄する
        （=「別プロセスで再起動した」のと等価）。
        """
        ini, stub = project
        Config(ini)

        ini.write_text("[REPORT]\nCOUNT = 10\nNAME = 月次\n", encoding="utf-8")
        reset_cached_config()
        Config(ini)

        assert "NAME: str" in stub.read_text(encoding="utf-8")

    def test_broken_stub_is_restored(self, project):
        """スタブが手で書き換えられていても、**別プロセスでの再実行**で正しい内容に戻ることを確認する。

        同一プロセス内では ``Config(path)`` がキャッシュ済みのインスタンスを返すため、
        スタブが壊れた状態のまま ``Config(ini)`` を呼んでも ``update_stub`` は
        再実行されず、壊れたスタブは直らない（これも意図した挙動）。 実務では
        別プロセスで再実行されるため、キャッシュが破棄されてから ``update_stub``
        が走る。 ここでその挙動を再現するため、 2 回目の ``Config(ini)`` の前に
        ``reset_cached_config()`` でキャッシュを破棄する。
        """
        ini, stub = project
        Config(ini)
        stub.write_text("# 壊れた内容", encoding="utf-8")

        reset_cached_config()
        Config(ini)

        assert "COUNT: int" in stub.read_text(encoding="utf-8")

    def test_no_stub_without_config_py(self, tmp_path):
        """src/config.py がないプロジェクトではスタブを作らないことを確認する。

        （.pyi 単体では補完に使えず、無関係なフォルダを汚さないため）
        """
        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nK = v\n", encoding="utf-8")

        Config(ini)

        assert not (tmp_path / "config.pyi").exists()
        assert not (tmp_path / "src" / "config.pyi").exists()


class TestCleanupStaleTmp:
    """一時ファイル残骸の自動掃除のテスト。

    ``atomic_write`` が ``~{stem}.{hex}{suffix}`` で一時ファイルを作るので、
    ``cleanup_stale_tmp`` もこの形（先頭 ``~`` + 拡張子）に合わせて拾う。
    """

    def test_old_tmp_removed_fresh_tmp_kept(self, tmp_path):
        """古い残骸（``atomic_write`` 命名）は削除され、新しい残骸は残る。"""
        import os

        from comken.core.files.ops import cleanup_stale_tmp

        target = tmp_path / "config.pyi"
        # ``atomic_write`` の命名規則 ``~{stem}.{hex}{suffix}`` に合わせた残骸
        stale = tmp_path / f"~config.{'deadbeef' * 4}.pyi"
        stale.write_text("残骸", encoding="utf-8")
        os.utime(stale, (0, 0))  # 大昔の更新日時にする
        fresh = tmp_path / "~config.cafef00d.pyi"
        fresh.write_text("書き込み中かもしれない", encoding="utf-8")

        cleanup_stale_tmp(target)

        assert not stale.exists()
        assert fresh.exists()

    def test_unrelated_files_not_touched(self, tmp_path):
        """対象と無関係のファイルは削除されないことを確認する。"""
        import os

        from comken.core.files.ops import cleanup_stale_tmp

        target = tmp_path / "config.pyi"
        other = tmp_path / "data.csv"
        other.write_text("業務データ", encoding="utf-8")
        os.utime(other, (0, 0))

        cleanup_stale_tmp(target)

        assert other.exists()

    def test_config_cleans_stale_stub_tmp(self, tmp_path):
        """Config() 実行時にスタブの残骸が ``atomic_write`` 命名で掃除されることを確認する。"""
        import os

        ini = tmp_path / "config.ini"
        ini.write_text("[S]\nK = v\n", encoding="utf-8")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "config.py").write_text(
            "from comken.core.config import Config\nCONFIG = Config()\n", encoding="utf-8"
        )
        # ``atomic_write`` の命名規則 ``~{stem}.{hex}{suffix}`` に合わせた残骸
        stale = tmp_path / "src" / f"~config.{'deadbeef' * 4}.pyi"
        stale.write_text("残骸", encoding="utf-8")
        os.utime(stale, (0, 0))

        Config(ini)

        assert not stale.exists()
        assert (tmp_path / "src" / "config.pyi").exists()

    def test_atomic_write_renamed_orphan_is_cleaned_up(self, tmp_path):
        """``atomic_write`` が残した ``~`` 付きの残骸を ``cleanup_stale_tmp`` が拾える。

        プロセスが ``os.replace`` の直前に kill されると ``atomic_write`` の
        命名規則（先頭 ``~``）の一時ファイルが残る。 ``cleanup_stale_tmp`` が
        その形を実際に消せることを、 ダミーの残骸ファイルで確かめる。
        """
        import os

        from comken.core.files.ops import cleanup_stale_tmp

        target = tmp_path / "data.csv"
        # ``atomic_write`` の命名規則 ``~{stem}.{hex}{suffix}`` のダミー残骸を置く
        orphan = tmp_path / f"~data.{'deadbeef' * 4}.csv"
        orphan.write_text("前回クラッシュ時の残骸", encoding="utf-8")
        os.utime(orphan, (0, 0))  # 大昔の mtime にする

        # ``cleanup_stale_tmp`` を呼ぶと ``atomic_write`` 命名の残骸を消せる
        cleanup_stale_tmp(target)

        assert not orphan.exists()
        assert not target.exists()

    def test_legacy_pid_named_orphan_is_cleaned_up(self, tmp_path):
        """旧命名の残骸 ``{name}.{pid}.tmp`` も拾える（移行措置）。

        ``atomic_write`` 統一前の ``_write_stub_atomic`` が ``{name}.{pid}.tmp``
        で一時ファイルを作っていた。 既に配布済みの環境にこの命名規則の残骸が
        残っている可能性があり、 ``cleanup_stale_tmp`` は当面の間それも拾う
        （``comken/core/files/ops.py`` の実装コメント参照）。
        """
        import os

        from comken.core.files.ops import cleanup_stale_tmp

        target = tmp_path / "config.pyi"
        stale = tmp_path / "config.pyi.12345.tmp"
        stale.write_text("旧命名の残骸", encoding="utf-8")
        os.utime(stale, (0, 0))

        cleanup_stale_tmp(target)

        assert not stale.exists()

    def test_legacy_hex_named_orphan_is_cleaned_up(self, tmp_path):
        """旧命名の残骸 ``{name}.{hex}.tmp`` も拾える（移行措置）。

        ``atomic_write`` 統一前の ``_save_all``（credentials）が
        ``{name}.{hex}.tmp`` で一時ファイルを作っていた。 上記と同じ理由で
        ``cleanup_stale_tmp`` が拾う。
        """
        import os

        from comken.core.files.ops import cleanup_stale_tmp

        target = tmp_path / "credentials.json"
        stale = tmp_path / "credentials.json.deadbeef.tmp"
        stale.write_text("旧命名の残骸", encoding="utf-8")
        os.utime(stale, (0, 0))

        cleanup_stale_tmp(target)

        assert not stale.exists()

    def test_legacy_orphan_fresh_is_kept(self, tmp_path):
        """旧命名の新しい一時ファイルは並行実行の可能性があるため残す。"""
        from comken.core.files.ops import cleanup_stale_tmp

        target = tmp_path / "config.pyi"
        fresh = tmp_path / "config.pyi.99999.tmp"
        fresh.write_text("書き込み中かもしれない", encoding="utf-8")

        cleanup_stale_tmp(target)

        assert fresh.exists()


class TestConfigSubclassing:
    """``Config`` を継承しようとすると ``ConfigError`` で
    はっきり止まることを確かめる回帰テスト。

    ``Config.__new__`` はパス単位でキャッシュ済みの素の ``Config`` を返すため、
    サブクラス側でメソッドを足しても ``AttributeError`` で黙って壊れる。継承した
    時点で例外を出し、「代わりに ``from comken import config`` で読む」形へ誘導する。
    """

    def test_subclassing_raises_with_diagnostic_message(self):
        """``class AppConfig(Config)`` の定義時点で例外が送出される。

        ``__init_subclass__`` はクラス定義時に走るため、 ``exec`` で安全に
        失敗を観測する。メッセージに「サブクラス名」「``from comken import config``」
        「``AttributeError``」の 3 点が含まれることを確かめる（壊れたときに「どう
        書き直すべきか」が読み取れる形を維持する回帰テスト）。
        """
        snippet = (
            "from comken.core.config import Config\n"
            "from comken.exceptions import ConfigError\n"
            "captured = None\n"
            "try:\n"
            "    class AppConfig(Config):\n"
            "        pass\n"
            "except ConfigError as exc:\n"
            "    captured = str(exc)\n"
        )
        namespace: dict[str, object] = {}
        exec(snippet, namespace)

        captured = cast("str | None", namespace["captured"])
        assert captured is not None, "継承が例外を送出せずにクラス定義が完了した"
        assert "AppConfig" in captured
        assert "from comken import config" in captured
        assert "AttributeError" in captured
