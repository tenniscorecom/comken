"""``comken.core.text.normalize``（比較のための正規化）のテスト。"""

import pandas as pd
import pytest

from comken.core.text import normalize, zero_pad


class TestNormalize:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, ""),
            ("ＡＢＣ１２３", "ABC123"),  # 全角英数 → 半角
            ("ｶﾞ", "ガ"),  # 半角カナ → 全角カナ
            ("カナ", "カナ"),  # 全角カナはそのまま（Excel の ASC とは違う）
            ("㈱山田①", "(株)山田1"),  # 合字・丸数字は展開
            ("　山田 ", "山田"),  # 全角空白・前後の空白
            (1000.0, "1000"),  # 整数値の小数は整数に
            (1000, "1000"),
            (0.5, "0.5"),
            ("1000", "1000"),
            ("0001", "0001"),  # 先頭ゼロの文字列は数値にしない
            (0, "0"),
            (False, "False"),
        ],
    )
    def test_known_values(self, value: object, expected: str) -> None:
        assert normalize(value) == expected

    def test_csv_string_and_excel_number_become_equal(self) -> None:
        assert normalize("1001") == normalize(1001) == normalize(1001.0)

    def test_inf_is_not_treated_as_integer(self) -> None:
        assert normalize(float("inf")) == "inf"

    @pytest.mark.parametrize("missing", [float("nan"), pd.NA, pd.NaT])
    def test_dataframe_missing_values_become_empty(self, missing: object) -> None:
        """DataFrame の空のセル（NaN・pd.NA・NaT）は ``None`` と同じく ``""``。"""
        assert normalize(missing) == ""

    def test_map_over_column_with_missing_values(self) -> None:
        keys = pd.Series(["Ａ１", None, 1001.0])
        assert keys.map(normalize).tolist() == ["A1", "", "1001"]


class TestZeroPad:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (1001, "0000001001"),
            (1001.0, "0000001001"),  # Excel の数値は小数点を付けない
            ("  12 ", "0000000012"),
            ("12345678901", "12345678901"),  # 桁が多いものは切り詰めない
            ("", ""),  # 空は空のまま（"0000000000" という別のキーにしない）
            (None, ""),
            (float("nan"), ""),  # DataFrame の空のセル
            (pd.NA, ""),
        ],
    )
    def test_known_values(self, value: object, expected: str) -> None:
        assert zero_pad(value, 10) == expected
