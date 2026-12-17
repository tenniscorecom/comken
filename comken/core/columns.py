"""comken/core/columns.py — Excel の列の指定（番号または列記号）を列番号にそろえる"""

from openpyxl.utils import column_index_from_string

from comken.exceptions import InvalidColumnError


def column_number(col: int | str) -> int:
    """列番号または列記号（A, B, AA…）を1始まりの列番号にそろえる。

    Raises:
        InvalidColumnError: 列記号として読めない文字列の場合。
    """
    if not isinstance(col, str):
        return int(col)
    try:
        return column_index_from_string(col)
    except ValueError:
        raise InvalidColumnError(col) from None
