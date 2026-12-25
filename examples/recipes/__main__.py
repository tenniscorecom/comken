"""レシピの一覧を出す: ``python -m examples.recipes``"""

import inspect
import logging
from importlib import import_module
from types import ModuleType

from comken.core.logger import setup_local_logging

logger = logging.getLogger(__name__)

MODULE_NAMES = [
    "table_recipes",
    "csv_excel_recipes",
    "file_date_recipes",
    "salesforce_access_recipes",
    "integration_recipes",
    "pandas_recipes",
]


def load_modules() -> list[ModuleType]:
    """レシピのファイルを、一覧に出す順に読み込む。"""
    return [import_module(f"examples.recipes.{name}") for name in MODULE_NAMES]


def list_recipes(module: ModuleType) -> dict[str, str]:
    """ファイルの中のレシピを、関数の名前 → 説明の 1 行目で返す。"""
    return {
        name: (inspect.getdoc(function) or "").splitlines()[0]
        for name, function in inspect.getmembers_static(module, inspect.isfunction)
        if function.__module__ == module.__name__ and not name.startswith("_")
    }


def main() -> None:
    for module in load_modules():
        recipes = list_recipes(module)
        lines = [f"  {name}: {summary}" for name, summary in recipes.items()]
        logger.info("%s（%d 個）\n%s", module.__name__, len(recipes), "\n".join(lines))


if __name__ == "__main__":
    setup_local_logging()
    main()
