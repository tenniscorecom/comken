"""comken/core/types.py — 表やセルを扱う API の注釈に使う、共通の型の名前。

注釈に使うときは、ここから 1 行で import する（``from comken.core.types import Row``）。
複数のモジュールの引数や戻り値に出てくる型だけを置く。1 つのモジュールの中でしか使わない型は、
そのモジュールに置く。
"""

from datetime import datetime
from typing import Any

# 1 行ずつ返す API（``iter_rows()`` など）の 1 行。表全体は pandas の DataFrame で扱う
Row = dict[str, Any]

# セルに書き込める値（CSV・Excel 共通）
Value = str | int | float | bool | datetime
