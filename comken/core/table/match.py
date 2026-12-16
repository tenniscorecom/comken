"""comken/core/table/match.py — Table 同士をキーで突合し、一致・不一致に分ける。

``Table.match(other, key=..., other_key=...)`` の薄いメソッドから呼ばれる、
内部のコア処理を置く。キーは ``comken.core.text.normalize`` でそろえてから比べる
（``Table.diff()`` / ``Table.transfer_from()`` と同じ規則）。CSV の ``"1001"`` と
Excel の ``1001.0`` は同じキーになるが、``"0001"`` と ``1`` は別のキーになる
（先頭ゼロを付けてそろえたいときは、先に ``map_column`` と ``zero_pad`` で整える）。
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from comken.core.table.diff import index_by_key
from comken.core.table.model import Table
from comken.core.text import normalize
from comken.core.types import Row
from comken.exceptions.tables import InvalidTableInputError, TableError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MatchResult:
    """``Table.match()`` の結果。3 つとも新しい ``Table``。

    Attributes:
        matched: 相手にキーがあった ``self`` の行に、相手の列（キー列を除く）を
            右に足した表。行の順は ``self`` の順。
        only_self: 相手にキーが無かった ``self`` の行（``self`` の列構成）。空キーの行も含む。
        only_other: ``self`` のどの行ともキーが一致しなかった相手の行（相手の列構成）。
            空キーの行も含む。
    """

    matched: Table
    only_self: Table
    only_other: Table


def _key_list(key: str | Sequence[str]) -> list[str]:
    """``"ID"`` と ``["支店", "ID"]`` のどちらで渡されても列名のリストにする。"""
    return [key] if isinstance(key, str) else list(key)


def _row_key(row: Row, columns: list[str]) -> tuple[str, ...]:
    """行のキーを ``normalize`` でそろえたタプルにする。"""
    return tuple(normalize(row[column]) for column in columns)


def match_tables(
    left: Table,
    right: Table,
    *,
    key: str | Sequence[str],
    right_key: str | Sequence[str] | None = None,
) -> MatchResult:
    """``left`` と ``right`` をキーで突合する（``Table.match()`` のコア処理）。

    直接呼ぶことは想定していない。引数と例外は ``Table.match()`` を参照。
    """
    if not isinstance(right, Table):
        raise InvalidTableInputError("Table.match の other には Table を指定してください。")
    left_keys = _key_list(key)
    right_keys = left_keys if right_key is None else _key_list(right_key)
    if not left_keys or len(left_keys) != len(right_keys):
        raise TableError(
            f"キー列の数が合いません（self: {left_keys}、other: {right_keys}）。"
            "\n対処: key と other_key に同じ数の列名を指定してください。"
        )
    left._check_columns(left_keys)
    right._check_columns(right_keys)

    added_columns = [column for column in right.columns if column not in right_keys]
    collisions = [column for column in added_columns if column in left.columns]
    if collisions:
        raise TableError(
            f"突合する 2 つの表に、同じ名前の列があります: {', '.join(collisions)}"
            "\n対処: other.select(...) で要らない列を外すか、"
            'other.select("ID", "新しい列名", aliases={"新しい列名": "元の列名"}) のように'
            "名前を変えてから突合してください。"
        )

    logger.debug(
        "Table match 開始: self=%d 行, other=%d 行, key=%s, other_key=%s",
        len(left),
        len(right),
        left_keys,
        right_keys,
    )
    right_rows = right.to_rows()
    # 相手側のキーが重複していると、どの行の列を足すか決められないので止める
    # （TableDuplicateKeyError）。self 側の重複は許す（明細 × マスタの突合のため）。
    right_index = index_by_key(right_rows, right_keys)

    matched_rows: list[Row] = []
    only_left_rows: list[Row] = []
    used_keys: set[tuple[str, ...]] = set()
    for row in left.to_rows():
        row_key = _row_key(row, left_keys)
        # 空キー（正規化後 "" を含む）は index_by_key が索引に入れないので、ここで未一致になる
        partner = right_index.get(row_key)
        if partner is None:
            only_left_rows.append(row)
            continue
        used_keys.add(row_key)
        matched_rows.append(row | {column: partner[column] for column in added_columns})
    only_right_rows = [row for row in right_rows if _row_key(row, right_keys) not in used_keys]

    matched_types = left.types | {
        column: right.types[column] for column in added_columns if column in right.types
    }
    result = MatchResult(
        matched=Table._from_normalized_rows(
            [*left.columns, *added_columns], matched_rows, types=matched_types
        ),
        only_self=Table._from_normalized_rows(left.columns, only_left_rows, types=left.types),
        only_other=Table._from_normalized_rows(right.columns, only_right_rows, types=right.types),
    )
    logger.debug(
        "Table match 完了: matched=%d 行, only_self=%d 行, only_other=%d 行",
        len(result.matched),
        len(result.only_self),
        len(result.only_other),
    )
    return result


__all__ = ["MatchResult"]
