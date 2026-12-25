"""comken/core/table/model.py — 保存先を持たない表データモデル。

Table はメモリ上の行だけを担当します。CSV や Excel の保存処理をここへ
入れないことで、加工処理とファイル I/O の責任を分けています。
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from itertools import pairwise
from operator import itemgetter
from typing import TYPE_CHECKING, Any, Self

from comken.core.table.hierarchy import (
    SUBTOTAL_SUFFIXES,
    SUBTOTAL_WORDS,
    HierarchyResult,
    split_hierarchy_rows,
)
from comken.core.text import normalize
from comken.core.types import Row, TypeMap
from comken.exceptions.tables import (
    TableColumnNotFoundError,
    TableDuplicateKeyError,
    TableError,
)

if TYPE_CHECKING:
    import pandas as pd

    from comken.core.table.diff import DiffResult
    from comken.core.table.match import MatchResult
    from comken.core.table.transfer import TransferResult

logger = logging.getLogger(__name__)

# ``print(table)`` で見せる行数と、1セルの最大表示幅
_PREVIEW_ROW_LIMIT = 10
_CELL_WIDTH_LIMIT = 40

# エラーメッセージに出す repr の最大文字数
_REPR_LENGTH_LIMIT = 80


class Table:
    """列と辞書行をメモリで扱う表。

    CSVやExcelに直接依存しないため、加工処理をファイルI/Oから分離できます。
    ``types`` は入力時に明示された列だけを変換し、暗黙の型推測は行いません。
    空の値は ``None`` ではなく空文字 ``""`` にそろえます（``None`` と ``""`` を区別しません）。
    """

    def __init__(
        self,
        columns: list[str] | tuple[str, ...],
        rows: list[Row],
        *,
        types: TypeMap | None = None,
    ) -> None:
        """列名と行から表を作る。``types`` の型変換はここで 1 回だけ行う。

        列名の重複・行が dict でない・列の過不足・型変換の失敗は ``TableError`` で止める。
        """
        self.columns = list(columns)
        # 列名は表のどの処理でもキーとして使う（select / group_by / index など）。
        # 重複しているとどれの値か決められないので、作る時点で止める。
        if len(self.columns) != len(set(self.columns)):
            raise TableError("列名は重複させられません。")
        self.types = dict(types or {})
        # 行は 1 つずつ ``_normalize()`` へ通してから入れる。列の過不足・空の
        # そろえ・型変換を 1 か所に集約し、select / filter などは整形済み前提で扱う。
        self._rows: list[Row] = [
            self._normalize(row, row_number) for row_number, row in enumerate(rows, 1)
        ]
        logger.debug(
            "Table 構築: %d 列, %d 行, 型変換 %d 列",
            len(self.columns),
            len(self._rows),
            len(self.types),
        )

    def _normalize(self, row: object, row_number: int) -> Row:
        """1 行を ``Table`` に入れる形に整える（列の過不足の検査と型変換）。

        ``row_number`` は 1 始まりの行番号。例外メッセージと型変換のエラーに出す。
        """
        if not isinstance(row, Mapping):
            # 行が dict でないまま「列名が一致しません」まで進むと、
            # 利用者には原因の分からない的外れなメッセージしか出ない。
            raise TableError(
                f"Table の{row_number}件目の行が dict ではありません"
                f"（{type(row).__name__}）: {_short_repr(row)}\n"
                '対処: 行は {"列名": 値} の dict で渡してください。'
            )
        missing = [column for column in self.columns if column not in row]
        extra = [column for column in row if column not in self.columns]
        if missing or extra:
            raise TableError(
                f"Table の{row_number}件目の列名が columns と一致しません。"
                f"不足列: {missing}、余分な列: {extra}。"
                "\n対処: 不足列と余分な列を直してください。"
                "列を絞る場合は select() を使ってください。"
            )
        # 空は ``""`` にそろえる（``None`` と ``""`` を区別しない）。CSV は空欄が ``""``、
        # Excel / Access は ``None`` で返ってくるため、Table に入れる時点で 1 回だけそろえる
        normalized = {column: ("" if value is None else value) for column, value in row.items()}
        for column in self.types:
            if column not in self.columns:
                continue
            normalized[column] = self._convert_one(column, normalized[column], row_number)
        return normalized

    def _convert_one(self, column: str, value: Any, row_number: int) -> Any:
        """``self.types[column]`` で 1 つの値を変換する（``concat()`` からも使う）。"""
        converter = self.types[column]
        try:
            return converter(value)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as exc:
            # 値は顧客情報のことがあるので出さない。空欄かどうかと型名だけ
            shown = "空欄" if value == "" else f"値（{type(value).__name__}）"
            raise TableError(
                f"Table の{row_number}件目、列「{column}」の{shown}を型変換できません。"
                "\n対処: 表示された行番号・列名の値を、"
                "指定した型へ変換できる内容に直してください。"
                "空欄を許す列は、空のとき何を返すかを関数で書いてください"
                '（例: types={"金額": lambda v: int(v) if v != "" else 0}）。'
            ) from exc

    @classmethod
    def _from_normalized_rows(
        cls,
        columns: list[str] | tuple[str, ...],
        rows: list[Row],
        types: TypeMap | None = None,
    ) -> Table:
        """既に types 変換済みの行から Table を作る（変換関数を再実行しない内部専用）。

        select() / filter() / group_by() / concat() のように、値が既に元の
        Table で変換済みであることを呼び出し側が保証できるときだけ使う。
        通常の ``Table(...)`` と違い ``_normalize()`` を通さないため、列の
        過不足チェックも行わない（呼び出し側の責任で ``columns`` と ``rows`` の
        列が一致していること）。

        渡された行は ``dict(row)`` でコピーしてから保持する（Table 間で行
        オブジェクトの参照を共有しない、という既存の不変条件を保つため）。
        """
        instance = cls.__new__(cls)
        instance.columns = list(columns)
        if len(instance.columns) != len(set(instance.columns)):
            raise TableError("列名は重複させられません。")
        instance.types = dict(types or {})
        instance._rows = [dict(row) for row in rows]
        return instance

    def to_rows(self) -> list[Row]:
        """現在の行をコピーして返す。元のTableは変更しない。"""
        return [dict(row) for row in self._rows]

    def to_dataframe(self) -> pd.DataFrame:
        """分析用に、pandas の ``DataFrame`` にする。

        値は変えずに渡す。空欄は ``""`` のままなので、空欄のある列を計算に使うときは
        ``pd.to_numeric(df["金額"])`` で数にする。
        """
        # pandas は分析する人の PC にしか無いので、呼ばれたときだけ読み込む
        import pandas as pd

        return pd.DataFrame(self.to_rows(), columns=pd.Index(self.columns))

    @classmethod
    def from_dataframe(cls, df: pd.DataFrame, *, types: TypeMap | None = None) -> Table:
        """pandas の ``DataFrame`` から表を作る。

        空欄（``NaN`` / ``NaT`` / ``None``）は ``""`` にそろえる。列名は文字列にする。
        空欄のある整数の列は pandas の中で小数（``5.0``）になっているので、整数に戻す列は
        ``types=`` で指定する。

        名前の付いた index（``groupby()`` のキーなど）があれば ``TableError`` で止める。
        ``Table`` に index は無く、黙って捨てるとどの行か分からなくなるため。
        """
        index_names = [str(name) for name in df.index.names if name is not None]
        if index_names:
            raise TableError(
                f"DataFrame の index に列があります: {index_names}\n"
                "対処: df.reset_index() で列に戻してから渡してください。"
            )
        columns = [str(column) for column in df.columns]
        # 先に object にする。数値や日時の列のままでは "" を入れられない
        values = df.astype(object).where(df.notna(), "")
        rows = [
            dict(zip(columns, row, strict=True))
            for row in values.itertuples(index=False, name=None)
        ]
        return cls(columns, rows, types=types)

    def __getitem__(self, index: int) -> Row:
        """指定位置の行をコピーして返す。

        返るのはコピーなので、``table[0]["列"] = x`` と書いても Table は変わらない。
        複数行を欲しいときは ``table.to_rows()[1:]`` のように ``to_rows()`` を使う。

        ``int`` 以外（スライス・列名など）が渡されたときは ``TableError`` で
        止める。素通しすると、``table[0:1]`` は「行のリストの dict」になり、
        ``table["列名"]`` は ``TypeError`` になって、どちらも意味のない結果が
        返っていた。
        """
        if isinstance(index, bool) or not isinstance(index, int):
            raise TableError(self._invalid_index_message(index))
        return dict(self._rows[index])

    @staticmethod
    def _invalid_index_message(index: Any) -> str:
        """``__getitem__`` に ``int`` 以外が来たときのメッセージを作る。

        渡されたものに応じて「どうすればいいか」を変える（スライスなら
        ``to_rows()``、列名なら ``column()``）。
        """
        if isinstance(index, slice):
            return (
                f"Table の添字にスライスは指定できません: {index!r}\n"
                "対処: 複数行は table.to_rows()[1:] のように to_rows() を使ってください。"
            )
        if isinstance(index, str):
            return (
                f"Table の添字に列名は指定できません: {index!r}\n"
                '対処: 列の値は table.column("列名") を使って取り出してください。'
            )
        return (
            f"Table の添字には整数を指定してください: {index!r}\n"
            "対処: 行は table[0] のように添字で取り出してください。"
        )

    def __iter__(self) -> Iterator[Row]:
        """各行のコピーを返す。反復中の変更は元のTableへ反映しない。"""
        for row in self._rows:
            yield dict(row)

    def __len__(self) -> int:
        """行数を返す。"""
        return len(self._rows)

    def __eq__(self, other: object) -> bool:
        """``Table`` 同士、または ``Table`` と行のリストを比較する。

        ``columns`` の順番も比較対象にする。``types``（変換関数）は比較しない。
        他の型とは比較せず ``NotImplemented`` を返す。
        """
        if isinstance(other, Table):
            # ``columns`` の**順番**が違う ``Table`` は等しくない（``concat`` が
            # 列順を揃える設計と揃える）。 ``types`` は比較に含めない（変換関数は
            # 表の中身ではないため）。
            return self.columns == other.columns and self.to_rows() == other.to_rows()
        if isinstance(other, list):
            return self.to_rows() == other
        # それ以外の型とは比較しない（``list`` を「中身の ``dict``」と誤判定しない
        # よう ``__eq__`` で ``False`` を返さず ``NotImplemented`` を返す）
        return NotImplemented

    def __repr__(self) -> str:
        """1行で表の規模と列名を示す（デバッグ表示・ログ用）。

        Example:
            >>> repr(Table(["ID", "名前"], [{"ID": "001", "名前": "山田"}]))
            "Table(1行 × 2列: ['ID', '名前'])"
        """
        return f"Table({len(self._rows)}行 × {len(self.columns)}列: {self.columns})"

    def __str__(self) -> str:
        """``print(table)`` で表の中身を人が読める形で見せる。

        1行目に ``Table 3行 × 2列``、その下に列名の行と先頭10行の値を
        `` | `` 区切りで並べる。全角文字は表示幅を2として数えるので、
        列の右側がそろう。10行を超えるときは最後に ``… 残り N 行`` を付ける。
        """
        # 見出し行と先頭 10 行だけを表示用に整形する。値は取り出さず、
        # 「見せる形」だけを作る（加工は Table の各メソッドが担当する）。
        header_cells = [_format_cell(column) for column in self.columns]
        body_cells = [
            [_format_cell(row.get(column, "")) for column in self.columns]
            for row in self._rows[:_PREVIEW_ROW_LIMIT]
        ]
        widths = [
            max(
                _display_width(header_cells[index]),
                max((_display_width(cells[index]) for cells in body_cells), default=0),
            )
            for index in range(len(self.columns))
        ]
        lines = [f"Table {len(self._rows)}行 × {len(self.columns)}列"]
        lines.append(_format_row(header_cells, widths))
        lines.extend(_format_row(cells, widths) for cells in body_cells)
        remaining = len(self._rows) - _PREVIEW_ROW_LIMIT
        if remaining > 0:
            lines.append(f"… 残り {remaining} 行")
        return "\n".join(lines)

    def replace(self, rows: list[Row]) -> Self:
        """表の全行を置き換え、同じTableを返す。"""
        self._rows = [self._normalize(row, row_number) for row_number, row in enumerate(rows, 1)]
        logger.debug("Table replace: %d 行", len(self._rows))
        return self

    def append(self, rows: list[Row] | Row) -> Self:
        """1行または複数行を末尾へ追加する。"""
        if isinstance(rows, Mapping):
            values = [rows]
        elif isinstance(rows, list):
            values = rows
        else:
            # 文字列やタプルを渡すと「1文字ずつ別の行」としか見えず、
            # 結局「余分な列」という的外れなメッセージになる。
            raise TableError(
                "append() には行（dict）か行のリストを渡してください"
                f"（{type(rows).__name__}）: {_short_repr(rows)}"
            )
        start = len(self._rows) + 1
        # 行番号は「追加した後の表での位置」。既存の行数の次から数える。
        normalized = [self._normalize(row, start + index) for index, row in enumerate(values)]
        self._rows.extend(normalized)
        logger.debug("Table append: +%d 行 (合計 %d 行)", len(normalized), len(self._rows))
        return self

    def select(self, *columns: str, aliases: Mapping[str, str] | None = None) -> Table:
        """指定した列だけを持つ新しいTableを返す。

        aliases に ``{欲しい列名: 実際にこのTableにある列名}`` を渡すと、
        列名が変わっていてもそちらから値を拾う（例えば CSV の見出しが
        リネームされていても、旧名で選び直せる）。結果の列名は常に
        columns 側（欲しい名前）に揃う。aliases に無い列は、そのままの
        名前で存在する前提で選ぶ。
        """
        aliases = aliases or {}
        actual_names = [aliases.get(column, column) for column in columns]
        self._check_columns(actual_names)
        # 選択されなかった列の変換関数まで持ち回らないよう、実際に選んだ
        # 列だけに絞った types を、結果の列名（columns 側）へ付け替えて渡す
        selected_types = {
            column: self.types[actual]
            for column, actual in zip(columns, actual_names, strict=True)
            if actual in self.types
        }
        result = Table._from_normalized_rows(
            list(columns),
            [
                {column: row[actual] for column, actual in zip(columns, actual_names, strict=True)}
                for row in self._rows
            ],
            types=selected_types,
        )
        logger.debug("Table select: %d 列, %d 行", len(result.columns), len(result))
        return result

    def rename(self, names: Mapping[str, str]) -> Table:
        """列の名前を変えた新しい Table を返す。``names`` は ``{今の名前: 新しい名前}``。

        書かなかった列はそのまま残り、列の順も変わらない。
        """
        self._check_columns(names)
        columns = [names.get(column, column) for column in self.columns]
        # 新しい名前がほかの列と重なると、select() が「重複」で止める
        return self.select(*columns, aliases=dict(zip(columns, self.columns, strict=True)))

    def filter(self, predicate: Callable[[Row], bool]) -> Table:
        """条件に一致する行だけを持つ新しいTableを返す。"""
        # predicate は利用者コードなので、渡すのはコピー（誤って行を書き換えても
        # 元の Table へ影響させない）。採用した行そのもの（コピーではない）を
        # rows へ集め、コピーは _from_normalized_rows() 側の1回だけにする
        # （以前は predicate 用・採用時・fast path 内の3重コピーになっていた）。
        rows = [row for row in self._rows if predicate(dict(row))]
        result = Table._from_normalized_rows(self.columns, rows, types=self.types)
        logger.debug("Table filter: %d 行 (元 %d 行)", len(result), len(self._rows))
        return result

    def column(self, name: str) -> list[Any]:
        """指定列の値を順番どおりに返す。"""
        self._check_columns([name])
        return [row[name] for row in self._rows]

    def add_column(self, column: str, values: Callable[[Row], Any] | list[Any]) -> Table:
        """右端に列を 1 つ足した、新しい Table を返す。元の Table は変えない。

        ``values`` は、行（dict）を受け取って値を返す関数か、行の順に並んだ値の list。
        全部の行に同じ値なら ``lambda row: 2026``。関数が ``None`` を返したら ``""`` にする。

        Raises:
            TableError: ``column`` の列がもうある、list の数が行の数と違う、
                関数が例外を出した（何件目か・列名が出る）。

        Example:
            >>> table = Table(["金額", "数量"], [{"金額": 300, "数量": 2}])
            >>> table.add_column("単価", lambda row: row["金額"] / row["数量"]).to_rows()
            [{'金額': 300, '数量': 2, '単価': 150.0}]
        """
        if column in self.columns:
            raise TableError(
                f"add_column: 列「{column}」はもうあります。"
                "\n対処: 今ある列の値を変えるなら map_column() を使ってください。"
            )
        if isinstance(values, list):
            if len(values) != len(self._rows):
                raise TableError(
                    f"add_column: 列「{column}」の値が {len(values)} 個で、"
                    f"行の数（{len(self._rows)}）と違います。"
                    "\n対処: 行と同じ順・同じ数の list を渡してください。"
                )
            new_values = values
        else:
            new_values = []
            for row_number, row in enumerate(self._rows, 1):
                try:
                    # 渡すのはコピー（関数の中で行を書き換えても、元の Table を変えない）
                    new_values.append(values(dict(row)))
                except Exception as exc:
                    raise TableError(
                        f"add_column: Table の{row_number}件目、列「{column}」の値を作る関数が"
                        f"エラーになりました（{type(exc).__name__}: {exc}）。"
                        "\n対処: その行の値を直すか、その値も扱えるように関数を直してください。"
                    ) from exc
        rows = [
            row | {column: "" if value is None else value}
            for row, value in zip(self._rows, new_values, strict=True)
        ]
        result = Table._from_normalized_rows([*self.columns, column], rows, types=self.types)
        logger.debug("Table add_column: 列「%s」を %d 行に足した", column, len(result))
        return result

    def map_column(self, column: str, func: Callable[[Any], Any]) -> Table:
        """指定列の値すべてに ``func`` をかけた、新しい Table を返す。

        行を ``for`` で回して ``replace()`` し直す代わりに使う。元の Table は変えない。
        ``func`` は 1 つの値を受け取り、新しい値を返す関数（``lambda`` でよい）。
        空のセルは ``""`` のまま ``func`` に渡るので、空を残したいなら ``func`` 側で扱う
        （``zero_pad`` は空を空のまま返す）。``func`` が ``None`` を返したら ``""`` にする。

        この列の ``types`` の変換関数は、結果に引き継がない（``func`` の後の値は、
        変換関数が返す型とは限らないため）。他の列の ``types`` はそのまま引き継ぐ。

        Args:
            column: 値を変える列名。
            func: 値を 1 つ受け取り、新しい値を返す関数。

        Returns:
            ``column`` の値だけを変えた新しい ``Table``（列と行の順は同じ）。

        Raises:
            TableColumnNotFoundError: ``column`` の列が無い。
            TableError: ``func`` が例外を出した（何件目・列名・値が出る）。

        Example:
            >>> table = Table(["ID", "金額"], [{"ID": 1001.0, "金額": 300}])
            >>> table.map_column("金額", lambda value: value * 2).column("金額")
            [600]
            >>> from comken.core.text import zero_pad
            >>> table.map_column("ID", lambda value: zero_pad(value, 10)).column("ID")
            ['0000001001']
        """
        self._check_columns([column])
        rows: list[Row] = []
        for row_number, row in enumerate(self._rows, 1):
            value = row[column]
            try:
                new_value = func(value)
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as exc:
                raise TableError(
                    f"map_column: Table の{row_number}件目、列「{column}」の値"
                    f"「{value}」で関数がエラーになりました（{type(exc).__name__}: {exc}）。"
                    "\n対処: 表示された行の値を直すか、その値も扱えるように関数を直してください。"
                ) from exc
            rows.append(row | {column: "" if new_value is None else new_value})
        types = {name: converter for name, converter in self.types.items() if name != column}
        result = Table._from_normalized_rows(self.columns, rows, types=types)
        logger.debug("Table map_column: 列「%s」の %d 行に関数をかけた", column, len(result))
        return result

    def index(self, key: str) -> dict[Any, Row]:
        """指定列をキーにした行の索引を返す。"""
        self._check_columns([key])
        # キーが重複した行は「どちらを索引の値にするか」決められないので止める。
        # 値は行のコピーを入れる。返った辞書を書き換えても元の表へ影響させないため。
        result: dict[Any, Row] = {}
        for row in self._rows:
            value = row[key]
            if value in result:
                logger.debug("Table index: キー重複を検出: %s=%r", key, value)
                raise TableDuplicateKeyError([key], value)
            result[value] = dict(row)
        logger.debug("Table index: %s で索引化, %d 件", key, len(result))
        return result

    def lookup(self, key: str, value: str) -> dict[str, Any]:
        """``key`` 列の値から ``value`` 列の値を引く辞書を返す（マスタを引く用）。

        キーは ``normalize`` でそろえる（``diff()`` / ``match()`` と同じ）。Access の数値
        ``1001`` と CSV の ``"1001"`` はどちらも ``"1001"`` になるので、引く側も
        ``normalize`` した値で引く。値は表の値のまま。

        空キーの行は入れない。空でないキーが重複していたら、どちらの値を使うか
        決められないので ``TableDuplicateKeyError`` で止める。

        Example:
            ルート局から施工班を引く::

                team_by_route = routes.lookup("ルート局", "施工班")
                team = team_by_route.get(normalize(row["ルート局"]), "")
        """
        self._check_columns([key, value])
        # キーは normalize でそろえてから引く（Access の 1001 と CSV の "1001" を
        # 同じものとして引くため）。空キーの行は引ける先が無いので入れない。
        result: dict[str, Any] = {}
        for row in self._rows:
            normalized = normalize(row[key])
            if not normalized:
                continue
            if normalized in result:
                raise TableDuplicateKeyError([key], normalized)
            result[normalized] = row[value]
        logger.debug("Table lookup: %s → %s, %d 件", key, value, len(result))
        return result

    def drop_duplicates(self, *keys: str) -> Table:
        """``keys`` の列の値が同じ行のうち、最初の 1 行だけを残した新しい Table を返す。

        値は ``normalize`` でそろえて比べる（``lookup()`` / ``match()`` と同じ）。新しい行を
        残したいときは、先に ``sort_by("日付", desc=True)`` で並べる。
        キーが全部空の行は、同じものと決められないので全部残す。
        """
        if not keys:
            raise TableError(
                "drop_duplicates() に、同じかどうかを見る列名が渡されていません。"
                '\n対処: table.drop_duplicates("列名") のように 1 つ以上渡してください。'
            )
        self._check_columns(keys)
        seen: set[tuple[str, ...]] = set()
        rows: list[Row] = []
        for row in self._rows:
            value = tuple(normalize(row[key]) for key in keys)
            if value in seen:
                continue
            if any(value):
                seen.add(value)
            rows.append(row)
        result = Table._from_normalized_rows(self.columns, rows, types=self.types)
        logger.debug("Table drop_duplicates: %d 行 → %d 行", len(self._rows), len(result))
        return result

    def group_by(self, key: str) -> dict[Any, Table]:
        """指定列の値ごとにTableを分けて返す。"""
        self._check_columns([key])
        # まず「キー → 行のリスト」を作り、あとから各グループを Table にする。
        # グループも同じ列・同じ types を持つので、整形済みの行をそのまま使える。
        grouped: dict[Any, list[Row]] = {}
        for row in self._rows:
            grouped.setdefault(row[key], []).append(row)
        result = {
            value: Table._from_normalized_rows(self.columns, rows, types=self.types)
            for value, rows in grouped.items()
        }
        logger.debug("Table group_by: %s で %d グループ", key, len(result))
        return result

    def sort_by(self, *columns: str, desc: bool = False) -> Table:
        """列の値で並べ替えた、新しい Table を返す。元の Table は変えない。

        複数の列を渡すと、左の列から順に比べる（1 列目が同じ行は 2 列目で比べる）。
        ``desc=True`` で、渡した列をすべて大きい順にする。同じ値の行は元の順のまま。

        **空（``""`` と ``None``）の行は、小さい順でも大きい順でも最後に置く。**
        Table は空を ``""`` で持つので、整数の列に空欄があると ``sorted()`` は
        ``TypeError`` で止まる。それを避けるのがこのメソッドの役目。
        文字列は文字コードの順に並ぶ（Excel の五十音順の並べ替えとは違う）。

        Args:
            *columns: 並べ替えに使う列名（1 つ以上）。
            desc: ``True`` で大きい順。既定は小さい順。

        Returns:
            並べ替えた新しい ``Table``（列と ``types`` は同じ）。

        Raises:
            TableError: 列名を 1 つも渡していない。または、空でない値の型が混ざっていて
                比べられない（例: 文字列の ``"100"`` と数値の ``100``）。
            TableColumnNotFoundError: 列が無い。

        Example:
            >>> table = Table(
            ...     ["担当", "金額"],
            ...     [
            ...         {"担当": "A", "金額": 300},
            ...         {"担当": "B", "金額": ""},
            ...         {"担当": "C", "金額": 100},
            ...     ],
            ... )
            >>> table.sort_by("金額").column("担当")
            ['C', 'A', 'B']
            >>> table.sort_by("金額", desc=True).column("担当")
            ['A', 'C', 'B']
        """
        if not columns:
            raise TableError(
                "sort_by() に並べ替える列名が渡されていません。"
                '\n対処: table.sort_by("列名") のように 1 つ以上渡してください。'
            )
        self._check_columns(columns)
        rows = list(self._rows)
        # 右の列から順に安定な並べ替えを重ねると、左の列ほど優先される
        for column in reversed(columns):
            filled = [row for row in rows if not _is_blank(row[column])]
            blank = [row for row in rows if _is_blank(row[column])]
            try:
                filled.sort(key=itemgetter(column), reverse=desc)
            except TypeError as exc:
                # 値そのものは顧客情報のことがあるので出さず、型の名前だけ示す
                type_names = ", ".join(sorted({type(row[column]).__name__ for row in filled}))
                raise TableError(
                    f"列「{column}」の値の型が混ざっていて並べ替えできません（{type_names}）。"
                    "\n対処: map_column() で型をそろえてから並べ替えてください"
                    f'（例: table.map_column("{column}", str)）。'
                ) from exc
            rows = filled + blank
        result = Table._from_normalized_rows(self.columns, rows, types=self.types)
        logger.debug("Table sort_by: %s で %d 行を並べ替えた", list(columns), len(result))
        return result

    def concat(self, *others: Table) -> Table:
        """同じ列定義の表を、渡した順に縦に連結する（``first.concat(*rest)``）。

        列の順番は異なっていても構わないが、列名の集合が異なる表は
        別のデータとして扱う。列不足を空欄で補うと、入力ミスに気づけず
        データ欠落につながるため、ここでは明示的にエラーにする。

        結果の型定義は ``self.types``。つなぐ表（以下 ``other``）の値は、``self.types`` に無い列は
        変換せずそのまま使う（``_normalize_row`` と同じく types のある列だけが
        変換対象のため）。``self.types`` にある列は、``other.types`` に
        ``self.types`` と**同じ変換関数（``is`` で同一のオブジェクト）**が
        設定されている列はそのまま使い、それ以外は ``self.types`` で変換する
        （変換済みの値に同じ変換を二重にかけないため）。``other.types`` は
        結果に引き継がない。
        """
        rows = [dict(row) for row in self._rows]
        for other in others:
            rows.extend(self._rows_to_concat(other))
        result = Table._from_normalized_rows(self.columns, rows, types=self.types)
        logger.debug("Table concat: %d 個の表をつないで %d 行", len(others) + 1, len(result))
        return result

    def _rows_to_concat(self, other: Table) -> list[Row]:
        """``other`` の行を、この表の列の順と ``types`` にそろえて返す（``concat()`` 用）。"""
        if set(self.columns) != set(other.columns):
            only_self = [column for column in self.columns if column not in other.columns]
            only_other = [column for column in other.columns if column not in self.columns]
            raise TableError(
                "concatする表の列名が一致しません。\n"
                f"こちらにだけある列: {only_self}\n"
                f"つなぐ表にだけある列: {only_other}\n"
                "対処: 列名の綴りを直すか、select() で両方の列をそろえてからつないでください。"
            )
        columns = self.columns
        # other 側の各列について、other.types に同じ変換関数が登録されていれば
        # 変換済みとみなしてそのまま使う（``is`` で同一判定する。非冪等な
        # converter を変換済みの値へ適用するのを避けるため）。
        # self.types に無い列は変換しない（types のない列は _normalize_row で
        # そのまま扱う方針と揃えるため）。それ以外の列は self.types で変換する。
        other_rows: list[Row] = []
        for row_number, row in enumerate(other._rows, 1):
            converted: Row = {}
            for column in columns:
                value = row[column]
                if column not in self.types:
                    # self.types に無い列は変換しない（_normalize_row と同じ方針）
                    converted[column] = value
                elif self.types[column] is other.types.get(column):
                    # other 側も同じ converter で変換済み → そのまま使う
                    converted[column] = value
                else:
                    # other が未変換／別関数で変換済み → self.types で揃える
                    converted[column] = self._convert_one(column, value, row_number)
            other_rows.append(converted)
        return other_rows

    def _check_columns(self, columns: Iterable[str]) -> None:
        """指定した列がすべて存在するか確かめる。無ければ ``TableColumnNotFoundError``。"""
        missing = [column for column in columns if column not in self.columns]
        if missing:
            raise TableColumnNotFoundError(missing, list(self.columns))

    def diff(self, other: Table, *, key: str) -> DiffResult:
        """self と other を ``key`` 列で突合し、差分を返す。

        CSV と Excel をまたいだ比較にも使える（"1000" と 1000 は同一視される）。
        正規化後の**空でない**キーがどちらの表でも重複していたら
        ``TableDuplicateKeyError`` を送出する（``Table.index()`` と同じ例外）。
        空キー（``normalize`` 後に ``""``。``None``・空白だけを含む）は
        突合対象外で、``self`` の空キー行は ``removed``、``other`` の空キー行は
        ``added`` に、**元表の行順で**入れる。空でないキーの重複は
        ``TableDuplicateKeyError`` で止める（同じ表に空キーが何行あっても
        エラーにならない）。

        Args:
            other: 突合先の ``Table``。
            key: 行を一意に識別するキー列名。

        Returns:
            ``DiffResult``（``added`` / ``removed`` / ``changed`` のどれも ``Table``）。
            ``changed`` は 1 行 = 1 セルの変更で、列は ``key`` / ``列`` / ``変更前`` /
            ``変更後``（1 つの行で 2 列が変わっていれば 2 行になる）。``key`` の値は
            正規化後の文字列。
        """
        from comken.core.table.diff import DiffResult, changes_table, diff_row, index_for_diff
        from comken.exceptions import ColumnNotFoundError

        logger.debug(
            "Table diff 開始: self=%d 行, other=%d 行, key=%s",
            len(self),
            len(other),
            key,
        )
        # 先に両方の表でキー列の有無を確かめる。データを見る前に止める。
        for target in (self, other):
            if key not in target.columns:
                raise ColumnNotFoundError(
                    f"キー列が見つかりません: {key}\n存在する列: {', '.join(target.columns)}"
                    "\n対処: Excel・CSV の列名を確認してください。"
                )
        # 両方の表を「キー → 行」の辞書にして突き合わせる。index_for_diff は
        # 行順を保った辞書を返すので、あとから元の行順を戻せる。
        self_rows = self.to_rows()
        other_rows = other.to_rows()
        self_by_key = index_for_diff(self_rows, key)
        other_by_key = index_for_diff(other_rows, key)

        # 空キー行は索引化されない（index_for_diff の挙動）ので、``added`` /
        # ``removed`` には元表を順に見て「空キーまたは相手側にキーが無い行」を
        # 集める。``index_for_diff`` は行順を保った dict を返すので、
        # キーが無い行を相手側の索引から順に取り出す形でも元表順が保たれる。
        removed_rows = [
            row
            for row in self_rows
            if normalize(row[key]) == "" or normalize(row[key]) not in other_by_key
        ]
        added_rows = [
            row
            for row in other_rows
            if normalize(row[key]) == "" or normalize(row[key]) not in self_by_key
        ]
        changed_cells: list[tuple[str, Any, dict[str, tuple[Any, Any]]]] = []
        for k, self_row in self_by_key.items():
            other_row = other_by_key.get(k)
            if other_row is None:
                continue
            columns = diff_row(self_row, other_row)
            if columns:
                changed_cells.append((k, None, columns))
        changed = changes_table(key, changed_cells)

        logger.debug(
            "Table diff 完了: added=%d 行, removed=%d 行, changed=%d セル",
            len(added_rows),
            len(removed_rows),
            len(changed),
        )
        return DiffResult(
            added=Table._from_normalized_rows(other.columns, added_rows, types=other.types),
            removed=Table._from_normalized_rows(self.columns, removed_rows, types=self.types),
            changed=changed,
        )

    def match(
        self,
        other: Table,
        *,
        key: str | Sequence[str],
        other_key: str | Sequence[str] | None = None,
    ) -> MatchResult:
        """``self`` と ``other`` をキーで突合し、一致した行・しなかった行に分ける。

        「A の表の顧客ID と B の表の ID で、合っているもの・合っていないもの」を
        1 回で取る。一致した行は、``self`` の行の右に ``other`` の列（キー列を除く）を
        足した ``matched`` に入る（明細の表にマスタの列を付ける使い方）。

        キーは ``normalize`` でそろえてから比べる（``diff()`` / ``transfer_from()`` と同じ）。
        CSV の ``"1001"`` と Excel の ``1001.0`` は一致するが、``"0001"`` と ``1`` は
        一致しない。桁をそろえたいときは、先に ``map_column`` と ``zero_pad`` で整える。
        空キーの行は突合せず、``only_self`` / ``only_other`` に入る。

        ``self`` のキーは重複してよい（同じ顧客の明細が何行あっても、それぞれに
        ``other`` の列が付く）。``other`` の空でないキーが重複していたら、どの行の列を
        付けるか決められないので ``TableDuplicateKeyError`` で止める。

        Args:
            other: 突合する相手の ``Table``。変更しない。
            key: ``self`` のキー列。``str`` なら 1 列、``Sequence[str]`` なら複合キー。
            other_key: ``other`` のキー列。省略すると ``key`` と同じ名前の列を使う。

        Returns:
            ``MatchResult``（``matched`` / ``only_self`` / ``only_other`` のどれも新しい
            ``Table``）。

        Raises:
            InvalidTableInputError: ``other`` が ``Table`` でない。
            TableError: ``key`` と ``other_key`` の列の数が違う。または、キー列以外に
                両方の表で同じ名前の列がある（``other.select(...)`` で外すか名前を変える）。
            TableColumnNotFoundError: キー列が無い。
            TableDuplicateKeyError: ``other`` の空でないキーが重複している。

        Example:
            明細（売上）に顧客マスタの列を付け、マスタに無い明細を別に取る::

                result = sales.match(customers, key="顧客ID", other_key="ID")
                result.matched     # 売上の列 + 顧客マスタの列（ID を除く）
                result.only_self   # 顧客マスタに無い売上の行
                result.only_other  # 売上が 1 件も無い顧客の行

            キーの桁が違う（片方は 10 桁 0 埋め）ときは、先にそろえる::

                from comken.core.text import zero_pad
                sales = sales.map_column("顧客ID", lambda value: zero_pad(value, 10))
                result = sales.match(customers, key="顧客ID", other_key="ID")
        """
        from comken.core.table.match import match_tables

        return match_tables(self, other, key=key, right_key=other_key)

    def transfer_from(
        self,
        read: Table,
        mapping: Mapping[str, str],
        *,
        read_key: str | Sequence[str],
        write_key: str | Sequence[str],
        where: Callable[[Row, Row], bool] | None = None,
    ) -> TransferResult:
        """``self``（転記先）に ``read``（転記元）をキー突合で転記する。

        ``self`` を Excel の表、``read`` を CSV の表だと思えば ``excel_table
        .transfer_from(csv_table, ...)`` と書けて、「Excel の表が CSV の表から
        転記を受ける」と向きが読める。``Table.diff()`` と同じく薄いメソッドで、
        コア処理は ``comken.core.table.transfer.transfer_tables`` に置く。

        1 回の呼び出しで「突合 → 転記 → 未一致行の収集」がすべて揃う。
        条件は ``where=`` に書く。結果は ``TransferResult``（``table`` /
        ``only_in_read`` / ``only_in_write`` / ``matched_count`` /
        ``transferred_count``）にまとめ、どれも新しい ``Table`` か数にして、
        入力とは辞書を共有しない。キーの重複は ``read`` / ``self`` のどちらも
        エラーになる（``TableDuplicateKeyError``）。

        Args:
            read: 転記元の ``Table``。変更しない。
            mapping: 「転記元の列名 → ``self`` の列名」の ``Mapping``。 1 個以上必須。
            read_key: ``read`` のキー列。 ``str`` なら 1 列、 ``Sequence[str]`` なら複合キー。
            write_key: ``self`` のキー列。 ``read_key`` と同じ要素数でなければならない。
            where: 任意の追加条件 ``(read_row, write_row) -> bool``。 ``True`` のときだけ
                転記する。 受け取るのはコピー（書き換えても結果にも入力にも影響しない）。
                判定だけ書く（行を直す処理は書かない）。 ログ出力は可。 例外はそのまま
                伝わる。 未一致の行では呼ばれない。 1 組につき 1 回。

        Returns:
            ``TransferResult``。 ``table`` が転記後の ``Table``（``self`` と同じ
            列・同じ行順・同じ行数の新しい ``Table``）、 ``only_in_read`` /
            ``only_in_write`` が未一致の行、 ``matched_count`` / ``transferred_count``
            が一致数と転記数。

        Raises:
            InvalidTableInputError: ``read`` が ``Table`` でない。
            TableError: ``mapping`` が空、 ``read_key`` と ``write_key`` の要素数が違う、
                ``mapping`` の転記先列が重複している。
            TableColumnNotFoundError: ``mapping`` の転記元列・転記先列、
                ``read_key`` / ``write_key`` の列が存在しない（データを読む前に出る）。

        Note:
            セルの値は ``str`` / ``int`` / ``float`` / ``bool`` / ``datetime`` などの
            **不変の値であること** を前提とする。 ``list`` や ``dict`` など変更可能な値を
            セルに入れた場合、浅いコピーによる共有は保証しない。

            ``result.table`` は転記した値に ``self.types`` の変換を 1 回かける。
            転記しなかった行・列には変換関数を再適用しない（呼び出し回数が増える不具合を
            防ぐため）。 ``self.types`` に無い列は変換しない。 変換できない値は
            ``TableError``（行番号・列名・値が出る）。

        Example:
            通常の転記::

                from comken.core.table import Table
                result = excel_table.transfer_from(
                    csv_table, mapping={"顧客名": "name", "金額": "amount"},
                    read_key="顧客ID", write_key="id",
                )
                result_table = result.table

            ``where`` で条件を満たす行だけ転記::

                def is_confirmed(read_row, write_row):
                    return read_row["金額"] > 0
                result = excel_table.transfer_from(
                    csv_table, mapping, read_key="id", write_key="id", where=is_confirmed,
                )

            未一致の行を別途処理する::

                for read_row in result.only_in_read:
                    ...  # read 側にしか無い行（self への新規追加候補）

                for write_row in result.only_in_write:
                    ...  # self 側にしか無い行（破棄候補）
        """
        from comken.core.table.transfer import transfer_tables

        return transfer_tables(
            read,
            self,
            mapping,
            read_key=read_key,
            write_key=write_key,
            where=where,
        )

    def split_hierarchy(
        self,
        levels: list[str] | tuple[str, ...],
        *,
        subtotal_words: Iterable[str] = SUBTOTAL_WORDS,
        subtotal_suffixes: Iterable[str] = SUBTOTAL_SUFFIXES,
    ) -> HierarchyResult:
        """階層の列を上の階層で埋め、小計の行を分けて ``HierarchyResult`` を返す。

        Excel で多い次のパターンを扱うための関数:

        - 上の階層はグループの最初の行にしか値が無い（下は空欄）
        - 途中に「小計」「合計」「野菜計」のような小計の行が挟まっている

        上の階層（``levels`` の前の方）に値があれば、その下の階層の ``current`` を
        空に戻し、前の中分類を持ち越さない。小計の判定は ``subtotal_words``
        との完全一致、``subtotal_suffixes`` の末尾一致、「現在のグループの
        代表名 + 計」の3段構えで、「計」で終わるだけの値（時計・会計など）は
        小計にしない。元の Table は変えない（新しい Table を返す）。

        Args:
            levels: 階層の列名（上から順）。1 つ以上。
            subtotal_words: 小計と完全一致で扱う値の iterable。既定は
                ``SUBTOTAL_WORDS = ("計", "小計", "合計", "総計")``。
            subtotal_suffixes: 小計として扱う接尾辞の iterable。既定は
                ``SUBTOTAL_SUFFIXES = ("小計", "合計", "総計")``。

        Returns:
            ``HierarchyResult``（``details`` / ``subtotals`` は ``Table``、
            ``unmatched`` は「計」で終わる値があるのに小計と判定しなかった行の
            件目（1始まり））。

        Raises:
            TableColumnNotFoundError: ``levels`` の列が存在しない。
            TableError: 階層の列に Excel のエラー値（``#REF!`` 等）がある。

        Example:
            >>> table = Table(
            ...     ["大分類", "中分類", "小分類", "金額"],
            ...     [
            ...         {"大分類": "食品", "中分類": "野菜", "小分類": "にんじん", "金額": 100},
            ...         {"大分類": None,   "中分類": None,   "小分類": "たまねぎ", "金額": 50},
            ...         {"大分類": None,   "中分類": "野菜計", "小分類": None,   "金額": 150},
            ...     ],
            ... )
            >>> result = table.split_hierarchy(["大分類", "中分類", "小分類"])
            >>> len(result.details)
            2
            >>> len(result.subtotals)
            1
        """
        levels_list = list(levels)
        self._check_columns(levels_list)
        if not levels_list:
            raise TableError("levels は 1 つ以上必要です。")
        words = tuple(subtotal_words)
        suffixes = tuple(subtotal_suffixes)
        logger.debug(
            "Table split_hierarchy 開始: %d 行, levels=%s",
            len(self),
            levels_list,
        )
        details_rows, subtotal_rows, unmatched = split_hierarchy_rows(
            self._rows,
            levels_list,
            subtotal_words=words,
            subtotal_suffixes=suffixes,
        )
        details = Table._from_normalized_rows(self.columns, details_rows, types=self.types)
        subtotals = Table._from_normalized_rows(self.columns, subtotal_rows, types=self.types)
        logger.debug(
            "Table split_hierarchy 完了: details=%d 行, subtotals=%d 行, unmatched=%d 行",
            len(details),
            len(subtotals),
            len(unmatched),
        )
        return HierarchyResult(details=details, subtotals=subtotals, unmatched=unmatched)

    def changes(self, *, key: str, order_by: str | None = None) -> Table:
        """``key`` の値ごとに行を分け、隣り合う行同士を比べる履歴の差分を取る。

        ``key`` の値（``normalize`` 後）ごとに行を分け、``order_by`` が指定されていれば
        その列の値の**昇順（古い順）**に**安定ソート**してから、**隣り合う行どうし**
        （1番目と2番目、2番目と3番目…）を比べる。値が変わったセルだけを、
        1 行 = 1 セルの ``Table`` で返す（列は ``key`` / ``order_by``（指定したとき。
        変更後の行の値）/ ``列`` / ``変更前`` / ``変更後``。``key`` の値は正規化後の文字列）。

        比べる列から ``key`` と ``order_by`` の列を除く（変更時刻は毎回違うので、
        含めると全部が「変わった」になる）。

        ``order_by`` が ``None`` なら、並べ替えずに表の並び順のまま比べる。

        返す順: キーが最初に出てきた順、その中は並べ替え後の順。

        空キー（``normalize`` 後に ``""``。``None``・空白だけを含む）の行は
        **無視する**。``Table.diff()`` / ``Table.transfer_from()`` と同じ規則で、
        空キー行は重複検査の対象にもならない。``order_by`` が空の空キー行も
        エラーにしない（そもそも対象から除かれるため）。

        Args:
            key: 履歴をまとめるキー列名。
            order_by: 並べ替えに使う列名。``None`` なら表の並び順のまま比べる。

        Returns:
            値が変わったセルの ``Table``（``Table.diff()`` の ``changed`` と同じ形）。

        Raises:
            TableColumnNotFoundError: ``key`` / ``order_by`` の列が無いとき。
            TableError: ``order_by`` の列に空 (``None`` / ``""``) の行がある、
                または値の型が混ざっていて比較できない (``TypeError``) とき。
        """
        from comken.core.table.diff import changes_table, diff_row

        logger.debug(
            "Table changes 開始: %d 行, key=%s, order_by=%s",
            len(self),
            key,
            order_by,
        )
        columns_to_check = [key] if order_by is None else [key, order_by]
        self._check_columns(columns_to_check)

        rows_by_key: dict[str, list[Row]] = {}
        for row in self._rows:
            normalized_key = normalize(row[key])
            # 空キー行は changes() の対象外（diff() / Table.transfer_from() と同じ規則）
            if normalized_key == "":
                continue
            rows_by_key.setdefault(normalized_key, []).append(row)

        if order_by is not None:
            for rows in rows_by_key.values():
                self._sort_changes_group(rows, order_by, key)

        exclude = {key, order_by} if order_by is not None else {key}
        # キーと order_by の列は比べない。変更時刻の列は毎回違うため、
        # 含めると全行が「変わった」ことになってしまう。
        changed_cells: list[tuple[str, Any, dict[str, tuple[Any, Any]]]] = []
        for normalized_key, rows in rows_by_key.items():
            if len(rows) < 2:
                continue
            for before_row, after_row in pairwise(rows):
                columns = diff_row(before_row, after_row)
                columns = {col: value for col, value in columns.items() if col not in exclude}
                if columns:
                    order_value = after_row[order_by] if order_by is not None else None
                    changed_cells.append((normalized_key, order_value, columns))
        result = changes_table(key, changed_cells, order_by=order_by)

        logger.debug("Table changes 完了: %d セル", len(result))
        return result

    @staticmethod
    def _sort_changes_group(rows: list[Row], order_by: str, key: str) -> None:
        """``changes()`` の 1 キー分の行を ``order_by`` 昇順で並べ替える（内部用）。

        ``order_by`` 列に空（``None`` / ``""``）の行がある、または値の型が混ざって
        いて ``sorted`` が ``TypeError`` を出すときは ``TableError`` に変換する。
        rows は破壊的にソートされる。
        """
        # 空セル（``None`` / ``""``）は並べ替えの基準にできない。どちらが
        # 古いか決められないため、利用側で埋めてから再実行してもらう。
        # 空キー行は既に除外済みなので、ここで空になるのは空でないキーの行だけ。
        empty_index = next(
            (index for index, row in enumerate(rows) if row[order_by] == ""),
            None,
        )
        if empty_index is not None:
            bad_row = rows[empty_index]
            raise TableError(
                f"列「{order_by}」に空の行があるため changes() で並べ替えできません。"
                f"（{key}={bad_row[key]!r}）"
                "\n対処: 空セルに履歴上の日時を埋めてから実行してください。"
            )
        try:
            sorted_rows = sorted(rows, key=lambda r: r[order_by])
        except TypeError as exc:
            raise TableError(
                f"列「{order_by}」の値の型が揃っていないため changes() で"
                f"並べ替えできません。"
                f"（{key}={rows[0][key]!r}）"
                f"\n対処: 列「{order_by}」の値を文字列か数値に揃えてください。"
            ) from exc
        rows[:] = sorted_rows


# ── 内部ヘルパー：``print(table)`` の表示 ──────────────────────────────────


def _is_blank(value: object) -> bool:
    """並べ替えで「空」とみなす値か。

    Table の空は ``""`` だが、``types=`` の変換関数が ``None`` を返すこともある。
    """
    return value is None or value == ""


def _short_repr(value: object) -> str:
    """エラーメッセージに出す用の repr（長すぎるものは切る）。"""
    return repr(value)[:_REPR_LENGTH_LIMIT]


def _char_width(char: str) -> int:
    """1文字の表示幅を返す（``unicodedata.east_asian_width`` が W / F / A なら 2、他は 1）。"""
    return 2 if unicodedata.east_asian_width(char) in ("W", "F", "A") else 1


def _display_width(text: str) -> int:
    """文字列の表示幅（全角文字は 2 として数える）を返す。"""
    return sum(_char_width(char) for char in text)


def _format_cell(value: object) -> str:
    """1セルの表示用の文字列にする（改行は表が崩れないよう ``\\n`` に見せる）。"""
    text = str(value).replace("\n", "\\n").replace("\r", "\\r")
    if _display_width(text) > _CELL_WIDTH_LIMIT:
        text = _truncate_cell(text)
    return text


def _truncate_cell(text: str) -> str:
    """長すぎるセルを表示幅の制限内に切って ``…`` を付ける。"""
    budget = _CELL_WIDTH_LIMIT - _char_width("…")
    kept: list[str] = []
    width = 0
    for char in text:
        char_width = _char_width(char)
        if width + char_width > budget:
            break
        kept.append(char)
        width += char_width
    return "".join(kept) + "…"


def _format_row(cells: list[str], widths: list[int]) -> str:
    """1行のセルを表示幅でそろえて `` | `` 区切りで並べる。"""
    padded = [
        cell + " " * (width - _display_width(cell))
        for cell, width in zip(cells, widths, strict=True)
    ]
    return " | ".join(padded)
