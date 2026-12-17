"""列の指定を列番号にそろえる関数のテスト。"""

import pytest

from comken.core.columns import column_number
from comken.exceptions import InvalidColumnError


class TestColumnNumber:
    @pytest.mark.parametrize(("col", "number"), [("B", 2), ("aa", 27), (2, 2)])
    def test_accepts_letter_and_number(self, col: int | str, number: int) -> None:
        assert column_number(col) == number

    @pytest.mark.parametrize("bad", ["", "A1", "あ"])
    def test_rejects_invalid_letter(self, bad: str) -> None:
        with pytest.raises(InvalidColumnError):
            column_number(bad)
