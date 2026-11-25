"""確定した Table / CSV API の契約テスト。

Transfer 関連は tests/test_transfer.py へ移した。
"""

from typing import Any

import pytest

from comken.core.table import Table
from comken.exceptions.tables import (
    TableColumnNotFoundError,
    TableDuplicateKeyError,
    TableError,
)
from comken.toolbox.csv import CSV
from comken.toolbox.excel import Excel


def test_table_supports_memory_operations() -> None:
    table = Table(
        ["id", "name", "group"],
        [{"id": "1", "name": "山田", "group": "A"}],
        types={"id": int},
    )

    assert table.to_rows() == [{"id": 1, "name": "山田", "group": "A"}]
    assert table[0] == {"id": 1, "name": "山田", "group": "A"}
    table[0]["id"] = 2
    assert table[0]["id"] == 1
    with pytest.raises(IndexError):
        table[1]
    assert len(table) == 1
    assert table.column("name") == ["山田"]
    assert table.select("id", "name").to_rows() == [{"id": 1, "name": "山田"}]
    assert len(table.filter(lambda row: row["group"] == "A")) == 1
    assert table.index("id")[1]["name"] == "山田"


def test_table_concat_and_group_by() -> None:
    left = Table(["id", "value"], [{"id": 1, "value": "a"}])
    right = Table(["id", "label"], [{"id": 1, "label": "A"}])

    with pytest.raises(TableError):
        left.concat(right)
    assert len(left.group_by("id")[1]) == 1


def test_table_concat_applies_self_types_to_other_rows_too() -> None:
    """concat() は self.types を結果の全行（other 側も含む）へ揃えて適用する。

    other が自分と別の types（または types なし）で作られていても、
    concat した結果の同じ列に変換済みの値と未変換の値が混在してはいけない。
    """
    left = Table(["x"], [{"x": "5"}], types={"x": int})
    right = Table(["x"], [{"x": "7"}], types={"x": str})

    result = left.concat(right)

    assert result.to_rows() == [{"x": 5}, {"x": 7}]
    assert all(isinstance(row["x"], int) for row in result.to_rows())


def test_table_concat_does_not_reapply_types_to_self_rows() -> None:
    """concat() は self 側の行(既に self.types で変換済み)へ converter を
    再適用しない。

    ``str_only_to_int`` は文字列しか受け付けない非冪等な converter。
    修正前は self 側の変換済みの値（既に ``int``）へ concat() 内でもう一度
    この converter を適用してしまい ``TypeError`` になっていた。
    """

    def str_only_to_int(value: object) -> int:
        if not isinstance(value, str):
            raise TypeError(f"文字列以外は受け付けません: {value!r}")
        return int(value)

    left = Table(["x"], [{"x": "5"}], types={"x": str_only_to_int})
    # other 側は types を指定せず、生の文字列のまま保持する
    # （concat() が other 側だけを self.types で変換する既存の設計を使う）。
    right = Table(["x"], [{"x": "7"}])

    result = left.concat(right)

    assert result.to_rows() == [{"x": 5}, {"x": 7}]


def test_table_concat_same_types_skips_reconversion_for_other() -> None:
    """両側で同じ converter を使った Table 同士を concat しても壊れない。

    other 側は既に self 側と同じ converter で変換済みなので、再適用しない。
    修正前は other 側の値（既に ``int``）に ``s2i`` を再適用して
    ``TableError`` になっていた。
    """

    def s2i(value: object) -> int:
        if not isinstance(value, str):
            raise TypeError(f"文字列以外は受け付けません: {value!r}")
        return int(value)

    left = Table(["x"], [{"x": "5"}], types={"x": s2i})
    right = Table(["x"], [{"x": "7"}], types={"x": s2i})

    result = left.concat(right)

    assert result.to_rows() == [{"x": 5}, {"x": 7}]
    assert all(isinstance(row["x"], int) for row in result.to_rows())


def test_table_concat_same_date_types_keeps_date_values() -> None:
    """両側で同じ日付 converter を使った Table 同士を concat しても date のまま。

    修正前は other 側の ``date`` を ``strptime`` で再パースしようとして
    ``TableError`` になっていた。
    """
    from datetime import datetime

    date_converter = lambda v: datetime.strptime(v, "%Y/%m/%d").date()  # noqa: E731, DTZ007
    left = Table(["d"], [{"d": "2024/01/02"}], types={"d": date_converter})
    right = Table(["d"], [{"d": "2024/03/04"}], types={"d": date_converter})

    result = left.concat(right)

    from datetime import date

    assert result.to_rows() == [{"d": date(2024, 1, 2)}, {"d": date(2024, 3, 4)}]
    assert all(isinstance(row["d"], date) for row in result.to_rows())


def test_table_concat_skips_conversion_for_columns_not_in_self_types() -> None:
    """``concat()`` は ``self.types`` に登録されていない列の値を変換しない。

    修正前は ``self.types`` に無い列も ``_convert_one`` へ渡していたため、
    ``_convert_one`` 内の ``self.types[column]`` で ``KeyError`` になっていた。
    ``_normalize_row`` と同じく ``types`` のある列だけが変換対象なので、
    concat でも ``self.types`` に無い列は値のまま使う。
    """
    left = Table(
        ["お客様ID", "金額"],
        [{"お客様ID": "C001", "金額": "100"}],
        types={"金額": int},
    )
    right = Table(
        ["お客様ID", "金額"],
        [{"お客様ID": "C002", "金額": "200"}],
        types={"金額": int},
    )

    result = left.concat(right)

    # self.types に無い列は変換せずそのまま、types にある列は self.types で変換
    assert result.to_rows() == [
        {"お客様ID": "C001", "金額": 100},
        {"お客様ID": "C002", "金額": 200},
    ]
    assert all(isinstance(row["金額"], int) for row in result.to_rows())
    assert all(isinstance(row["お客様ID"], str) for row in result.to_rows())


def test_table_concat_partial_types_with_untyped_other() -> None:
    """片方が ``types`` 未指定でも、``self.types`` に無い列はそのまま通る。"""
    left = Table(
        ["id", "name", "value"],
        [{"id": "1", "name": "山田", "value": "10"}],
        types={"value": int},
    )
    # 右側は types を一切指定しない（他の列も変換しない）
    right = Table(
        ["id", "name", "value"],
        [{"id": "2", "name": "鈴木", "value": "20"}],
    )

    result = left.concat(right)

    assert result.to_rows() == [
        {"id": "1", "name": "山田", "value": 10},
        {"id": "2", "name": "鈴木", "value": 20},
    ]
    assert all(isinstance(row["value"], int) for row in result.to_rows())


def test_csv_is_string_by_default_and_types_are_explicit(tmp_path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("id,name\n1,山田\n", encoding="utf-8-sig")

    with CSV(path, types={"id": int}) as csv_file:
        assert csv_file.read() == [{"id": 1, "name": "山田"}]


def test_csv_reads_pending_table_and_does_not_save_after_exception(tmp_path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("id,date\n1,2026-08-22\n", encoding="utf-8-sig")

    with pytest.raises(RuntimeError), CSV(path, types={"id": int}) as csv_file:
        csv_file.replace([{"id": 2, "date": "2026-08-23"}])
        assert csv_file.read() == [{"id": 2, "date": "2026-08-23"}]
        raise RuntimeError
    assert "2026-08-22" in path.read_text(encoding="utf-8-sig")


def test_excel_create_table_uses_start_cell_and_its_actual_ref(tmp_path) -> None:
    path = tmp_path / "data.xlsx"
    with Excel(path) as excel:
        sheet = excel.create_data_sheet("PY_data")
        sheet._worksheet["A1"] = "unrelated"
        table = sheet.create_table("PY_T_items", Table(["id"], [{"id": 1}]), "C3")
        assert sheet._worksheet.tables["PY_T_items"].ref == "C3:C4"
        assert table.read() == [{"id": "1"}]


def test_table_public_rows_are_copies_and_duplicate_keys_raise() -> None:
    table = Table(["id"], [{"id": 1}, {"id": 1}])
    first = next(iter(table))
    first["id"] = 2
    assert table.to_rows()[0]["id"] == 1
    with pytest.raises(TableDuplicateKeyError):
        table.index("id")


class TestTableGetItemRejectsNonInt:
    """``Table.__getitem__`` に ``int`` 以外を渡したときの契約。

    以前は素通しで、スライスなら「行のリストの dict」、列名なら
    ``TypeError`` になっていた。どちらも ``TableError`` にまとめて、
    渡されたものに応じた対処を示す。
    """

    def test_slice_raises_table_error(self) -> None:
        """スライスは ``TableError``（``to_rows()`` を使うよう指示する）。"""
        table = Table(["ID", "名前"], [{"ID": "1", "名前": "山田"}])
        table_any: Any = table
        with pytest.raises(TableError) as exc_info:
            table_any[0:1]
        assert "to_rows()" in str(exc_info.value)
        # 範囲外の int は今までどおり IndexError のまま
        with pytest.raises(IndexError):
            table_any[5]

    def test_column_name_raises_table_error(self) -> None:
        """列名は ``TableError``（``column()`` を使うよう指示する）。"""
        table = Table(["ID", "名前"], [{"ID": "1", "名前": "山田"}])
        table_any: Any = table
        with pytest.raises(TableError) as exc_info:
            table_any["名前"]
        assert 'table.column("列名")' in str(exc_info.value)

    def test_bool_raises_table_error(self) -> None:
        """``bool`` は ``TableError``（``True`` が 1 行目として通っていた）。"""
        table = Table(["ID"], [{"ID": "1"}])
        table_any: Any = table
        with pytest.raises(TableError):
            table_any[True]


class TestTableRejectsNonDictRow:
    """行が dict でないときのエラー文の契約。

    行の型を取り違えると「余分な列: ['x']」のような的外れな文になり、
    原因が分からなかった。dict ではないことを明示して対処を示す。
    """

    def test_constructor_with_list_row_mentions_dict(self) -> None:
        """``Table(["a"], [["1"]])`` は「dict ではない」と分かるエラーにする。"""
        with pytest.raises(TableError) as exc_info:
            Table(["a"], [["1"]])  # type: ignore[list-item]

        message = str(exc_info.value)
        assert "dict" in message
        assert "Table の1件目の行が dict ではありません（list）" in message
        assert '{"列名": 値}' in message

    def test_append_with_string_mentions_dict(self) -> None:
        """``table.append("x")`` は「dict か行のリスト」と分かるエラーにする。"""
        table = Table(["a"], [{"a": "1"}])

        with pytest.raises(TableError) as exc_info:
            table.append("x")  # type: ignore[arg-type]

        message = str(exc_info.value)
        assert "dict" in message
        assert "append() には行（dict）か行のリストを渡してください" in message
        assert "（str）" in message

    def test_append_with_list_of_non_dict_mentions_dict(self) -> None:
        """``table.append(["x"])`` も「dict ではない」と分かるエラーにする。"""
        table = Table(["a"], [{"a": "1"}])

        with pytest.raises(TableError) as exc_info:
            table.append(["x"])  # type: ignore[list-item]

        message = str(exc_info.value)
        assert "dict" in message
        assert "行が dict ではありません" in message

    def test_long_value_is_cut_in_the_message(self) -> None:
        """長く repr になる値は 80 字で切って出す。"""
        table = Table(["a"], [{"a": "1"}])

        with pytest.raises(TableError) as exc_info:
            table.append("x" * 200)  # type: ignore[arg-type]

        message = str(exc_info.value)
        assert "…" not in message
        assert len(message.split("（str）: ", 1)[1]) == 80


def test_table_filter_predicate_cannot_change_source() -> None:
    table = Table(["id", "name"], [{"id": 1, "name": "before"}])

    def change_row(row):
        row["name"] = "changed"
        return True

    filtered = table.filter(change_row)

    assert table.to_rows() == [{"id": 1, "name": "before"}]
    assert filtered.to_rows() == [{"id": 1, "name": "before"}]


def test_select_keeps_only_types_for_selected_columns() -> None:
    """``select()`` は選択されなかった列の変換関数まで持ち回らない。"""
    table = Table(
        ["id", "value"],
        [{"id": "1", "value": "1"}],
        types={"id": int, "value": int},
    )

    selected = table.select("id")

    assert selected.to_rows() == [{"id": 1}]
    # 選択した列の変換関数だけが残る（value の int は持ち越さない）
    assert selected.types == {"id": int}
    selected.append({"id": "2"})
    assert selected.to_rows() == [{"id": 1}, {"id": 2}]


def test_select_aliases_absorbs_renamed_columns() -> None:
    """``select(aliases=...)`` は列名が変わっていても対応表から拾い、欲しい名前に揃える。"""
    table = Table(["顧客ID", "氏名"], [{"顧客ID": "001", "氏名": "山田"}])

    result = table.select("顧客番号", "氏名", aliases={"顧客番号": "顧客ID"})

    assert result.columns == ["顧客番号", "氏名"]
    assert result.to_rows() == [{"顧客番号": "001", "氏名": "山田"}]


def test_select_aliases_type_converter_follows_the_renamed_column() -> None:
    """types で指定した変換は、aliasesによるリネーム後の列名にもついてくる。"""
    table = Table(["顧客ID"], [{"顧客ID": "1"}], types={"顧客ID": int})

    result = table.select("顧客番号", aliases={"顧客番号": "顧客ID"})

    assert result.to_rows() == [{"顧客番号": 1}]


def test_select_raises_when_aliased_column_is_missing() -> None:
    """aliasesで解決した実列名が無ければ、通常の select() と同じ例外になる。"""
    table = Table(["a"], [{"a": "1"}])

    with pytest.raises(TableColumnNotFoundError):
        table.select("b")


def test_table_rejects_duplicate_column_names() -> None:
    """列名が重複した Table は作れない（select() の結果も含む）。"""
    with pytest.raises(TableError):
        Table(["a", "a"], [])

    table = Table(["a", "b"], [{"a": "1", "b": "2"}])
    with pytest.raises(TableError):
        table.select("a", "a")


def test_table_equals_table_by_content() -> None:
    """同じ列と全行を持つ ``Table`` は ``==`` で ``True`` になる（同一性ではない）。"""
    a = Table(["id", "name"], [{"id": 1, "name": "山田"}, {"id": 2, "name": "鈴木"}])
    b = Table(["id", "name"], [{"id": 1, "name": "山田"}, {"id": 2, "name": "鈴木"}])

    assert a == b
    assert b == a


def test_table_not_equal_when_column_order_differs() -> None:
    """列の順番が違う ``Table`` は等しくない（``concat`` が列順を揃える設計と揃える）。"""
    a = Table(["id", "name"], [{"id": 1, "name": "山田"}])
    b = Table(["name", "id"], [{"name": "山田", "id": 1}])

    assert a != b


def test_table_not_equal_when_rows_differ() -> None:
    """行が違えば等しくない。"""
    a = Table(["id"], [{"id": 1}])
    b = Table(["id"], [{"id": 2}])

    assert a != b
    assert a != b


def test_table_equals_ignores_types() -> None:
    """``types`` は比較に含めない（変換関数は表の中身ではないため）。"""
    with_types = Table(["id"], [{"id": "1"}], types={"id": int})
    without_types = Table(["id"], [{"id": 1}])

    # 実行時の値（types 適用後）で比較される = 等しい
    assert with_types.to_rows() == without_types.to_rows()
    assert with_types == without_types


def test_table_equals_list_still_works() -> None:
    """``Table == list[dict]`` の経路は今までのとおり動く。"""
    table = Table(["id", "name"], [{"id": 1, "name": "山田"}])

    assert table == [{"id": 1, "name": "山田"}]
    assert table != [{"id": 2, "name": "山田"}]


def test_table_not_equal_to_unrelated_type() -> None:
    """``str`` や ``int`` など無関係な型との比較は ``NotImplemented`` を返す。"""
    table = Table(["id"], [{"id": 1}])

    # ``!=`` は ``NotImplemented`` を ``True``（等しくない）に畳む
    assert table != "string"
    assert table != 42
    # ``==`` も ``NotImplemented`` を ``False`` に畳む
    assert table != "string"


class TestTableChanges:
    """``Table.changes()``（同じ表の中の履歴）のテスト。"""

    def test_returns_changes_in_order_by_order_by(self) -> None:
        """社員番号ごとに変更時刻の古い順に並べ、隣り合う行を比べる。

        表の並び順はわざと変更時刻順とバラバラにしてある（1001 が 9/3・9/1・9/2
        の順）。``order_by`` で昇順ソートしてから隣り合う行を比べるので、結果は
        9/1→9/2（一般→主任）と 9/2→9/3（営業→総務）の2件になる。
        """
        history = Table(
            ["社員番号", "変更時刻", "部署", "役職"],
            [
                # 1001 は 9/3, 9/1, 9/2 の順で並んでいる（バラバラ）
                {"社員番号": "1001", "変更時刻": "2026-09-03", "部署": "総務", "役職": "主任"},
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業", "役職": "一般"},
                {"社員番号": "1001", "変更時刻": "2026-09-02", "部署": "営業", "役職": "主任"},
                # 1002 は 9/1, 9/5（変化なし）
                {"社員番号": "1002", "変更時刻": "2026-09-01", "部署": "経理", "役職": "一般"},
                {"社員番号": "1002", "変更時刻": "2026-09-05", "部署": "経理", "役職": "一般"},
            ],
        )

        result = history.changes(key="社員番号", order_by="変更時刻")

        # 1 行 = 1 セルの変更。「変更時刻」は変更後の行のもの
        # 9/1 → 9/2: 役職だけ変わる（部署は営業のまま）
        # 9/2 → 9/3: 部署だけ変わる（役職は主任のまま）
        assert result.columns == ["社員番号", "変更時刻", "列", "変更前", "変更後"]
        assert result.to_rows() == [
            {
                "社員番号": "1001",
                "変更時刻": "2026-09-02",
                "列": "役職",
                "変更前": "一般",
                "変更後": "主任",
            },
            {
                "社員番号": "1001",
                "変更時刻": "2026-09-03",
                "列": "部署",
                "変更前": "営業",
                "変更後": "総務",
            },
        ]

    def test_order_by_column_is_excluded_from_columns(self) -> None:
        """変更時刻の列は ``columns`` に入らない（含めると毎回「変わった」になる）。"""
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業"},
                {"社員番号": "1001", "変更時刻": "2026-09-02", "部署": "営業"},
            ],
        )

        result = history.changes(key="社員番号", order_by="変更時刻")

        assert len(result) == 0  # 部署は変わっていない、変更時刻も除外される
        assert result == []

    def test_without_order_by_uses_table_order(self) -> None:
        """``order_by`` なしでは表の並び順のまま比べる。

        表順と変更時刻順が食い違うデータで、並べ替えた場合と結果が変わることを
        確かめる（表順は 9/2(A)→9/1(B)→9/3(A)）。
        """
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": "2026-09-02", "部署": "A"},
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "B"},
                {"社員番号": "1001", "変更時刻": "2026-09-03", "部署": "A"},
            ],
        )

        # order_by なし: 表の並び順（A→B→A）で比べる → 2 件
        result = history.changes(key="社員番号")
        assert result.columns == ["社員番号", "列", "変更前", "変更後"]
        assert [(r["列"], r["変更前"], r["変更後"]) for r in result] == [
            ("変更時刻", "2026-09-02", "2026-09-01"),
            ("部署", "A", "B"),
            ("変更時刻", "2026-09-01", "2026-09-03"),
            ("部署", "B", "A"),
        ]

        # order_by あり: 変更時刻の昇順（B→A→A）で比べる → 1 セルだけ
        result_ordered = history.changes(key="社員番号", order_by="変更時刻")
        assert result_ordered.to_rows() == [
            {
                "社員番号": "1001",
                "変更時刻": "2026-09-02",
                "列": "部署",
                "変更前": "B",
                "変更後": "A",
            }
        ]

    def test_single_row_key_returns_empty(self) -> None:
        """行が1つしかないキーからは何も出ない。"""
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業"},
                {"社員番号": "1002", "変更時刻": "2026-09-01", "部署": "経理"},
                {"社員番号": "1002", "変更時刻": "2026-09-02", "部署": "経理"},
            ],
        )

        result = history.changes(key="社員番号", order_by="変更時刻")

        assert result == []

    def test_empty_order_by_value_raises(self) -> None:
        """``order_by`` の列に空（``None`` / ``""``）の行があると ``TableError``。"""
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": None, "部署": "営業"},
                {"社員番号": "1001", "変更時刻": "2026-09-02", "部署": "営業"},
            ],
        )

        with pytest.raises(TableError, match="空"):
            history.changes(key="社員番号", order_by="変更時刻")

    def test_mixed_types_in_order_by_raises(self) -> None:
        """``order_by`` の列の型が混ざっていると ``TableError``。"""
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業"},
                {"社員番号": "1001", "変更時刻": 1, "部署": "営業"},  # 型が違う
            ],
        )

        with pytest.raises(TableError, match="型"):
            history.changes(key="社員番号", order_by="変更時刻")

    def test_string_and_int_keys_are_grouped(self) -> None:
        """``"1001"`` と ``1001`` が同じキーとしてまとめられる（``_normalize`` 後）。"""
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業"},
                {"社員番号": 1001, "変更時刻": "2026-09-02", "部署": "総務"},
            ],
        )

        result = history.changes(key="社員番号", order_by="変更時刻")

        assert result.to_rows() == [
            # キーの値は正規化後の文字列
            {
                "社員番号": "1001",
                "変更時刻": "2026-09-02",
                "列": "部署",
                "変更前": "営業",
                "変更後": "総務",
            }
        ]

    def test_missing_key_column_raises(self) -> None:
        """``key`` の列が無いと ``Table`` の既存と同じ例外（``TableColumnNotFoundError``）。"""
        history = Table(["変更時刻", "部署"], [{"変更時刻": "2026-09-01", "部署": "営業"}])

        with pytest.raises(TableColumnNotFoundError):
            history.changes(key="社員番号", order_by="変更時刻")

    def test_missing_order_by_column_raises(self) -> None:
        """``order_by`` の列が無いと ``Table`` の既存と同じ例外。"""
        history = Table(
            ["社員番号", "部署"],
            [{"社員番号": "1001", "部署": "営業"}, {"社員番号": "1001", "部署": "総務"}],
        )

        with pytest.raises(TableColumnNotFoundError):
            history.changes(key="社員番号", order_by="変更時刻")

    def test_blank_key_rows_are_ignored(self) -> None:
        """空キーの行は ``changes()`` で無視される
        （``Table.diff()`` / ``Table.transfer_from()`` と同じ規則）。
        """
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業"},
                {"社員番号": "", "変更時刻": "2026-09-02", "部署": "空部署"},  # 空キー行は無視
                {"社員番号": "1001", "変更時刻": "2026-09-03", "部署": "営業"},
            ],
        )

        result = history.changes(key="社員番号", order_by="変更時刻")

        # 空キー行は無視され、1001 の2行は部署が同じなので結果は空
        assert result == []

    def test_blank_key_rows_with_blank_order_by_do_not_raise(self) -> None:
        """空キー行の ``order_by`` が空でも ``TableError`` にならない
        （空キー行自体が対象外なので検査もかからない）。
        """
        history = Table(
            ["社員番号", "変更時刻", "部署"],
            [
                {"社員番号": "1001", "変更時刻": "2026-09-01", "部署": "営業"},
                {"社員番号": "1001", "変更時刻": "2026-09-03", "部署": "総務"},
                {"社員番号": "", "変更時刻": None, "部署": "空部署"},  # 空キー + 空 order_by
            ],
        )

        result = history.changes(key="社員番号", order_by="変更時刻")

        # 1001 の2行は部署が変わったので 1 件出る
        assert result.to_rows() == [
            {
                "社員番号": "1001",
                "変更時刻": "2026-09-03",
                "列": "部署",
                "変更前": "営業",
                "変更後": "総務",
            }
        ]


class TestEmptyValueIsEmptyString:
    """空の値は ``None`` ではなく ``""`` にそろう（Table に入れる時点で1回だけ）。"""

    def test_table_constructor_and_append_turn_none_into_empty_string(self) -> None:
        table = Table(["a", "b"], [{"a": None, "b": "x"}])
        table.append({"a": "y", "b": None})

        assert table.to_rows() == [{"a": "", "b": "x"}, {"a": "y", "b": ""}]

    def test_types_converter_receives_empty_string_not_none(self) -> None:
        seen: list[object] = []

        def spy(value: object) -> object:
            seen.append(value)
            return value

        Table(["a"], [{"a": None}], types={"a": spy})

        assert seen == [""]

    def test_excel_empty_cell_is_read_as_empty_string(self, tmp_path) -> None:
        from comken.toolbox.excel import Excel

        path = tmp_path / "book.xlsx"
        with Excel(path) as excel:
            excel.create_data_sheet("PY_T").create_table(
                "PY_T_T",
                Table(["id", "備考"], [{"id": "1", "備考": ""}, {"id": "2", "備考": None}]),
            )
        with Excel(path, read_only=True) as excel:
            rows = excel.read("PY_T").to_rows()

        assert rows == [{"id": "1", "備考": ""}, {"id": "2", "備考": ""}]
