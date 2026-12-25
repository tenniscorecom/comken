"""レシピ集（examples/recipes）の実行例が、書いてある結果のとおりになること。"""

import doctest
import inspect

import pytest

from comken.services.salesforce_downloader import read_report
from comken.toolbox.access import AccessDatabase
from comken.toolbox.browser.sites.box import Box
from comken.toolbox.outlook import Outlook
from comken.toolbox.salesforce import SalesforceBase
from comken.toolbox.teams import TeamsNotifier
from comken.toolbox.windows.excel_com import ExcelCOMHandler
from examples.recipes import sample_data
from examples.recipes.__main__ import list_recipes, load_modules

EXAMPLES = [
    example
    for module in load_modules()
    for example in doctest.DocTestFinder(recurse=True).find(module, module.__name__)
    if example.examples
]


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example.name.split(".")[-1])
def test_recipe_returns_documented_result(example, tmp_path) -> None:
    example.globs["folder"] = tmp_path
    output: list[str] = []

    result = doctest.DocTestRunner().run(example, out=output.append)

    assert result.failed == 0, "".join(output)


def test_every_recipe_has_example() -> None:
    """実行例の無いレシピは、動かなくなっても気づけない。"""
    recipes = {
        f"{module.__name__}.{name}" for module in load_modules() for name in list_recipes(module)
    }

    assert recipes == {example.name for example in EXAMPLES}


def _parameters(function) -> list[tuple[str, object]]:
    return [(p.name, p.default) for p in inspect.signature(function).parameters.values()]


@pytest.mark.parametrize(
    ("fake", "real"),
    [
        (sample_data.FakeSalesforce, SalesforceBase),
        (sample_data.FakeAccess, AccessDatabase),
        (sample_data.FakeOutlook, Outlook),
        (sample_data.FakeTeams, TeamsNotifier),
        (sample_data.FakeBox, Box),
        (sample_data.FakeExcelCOM, ExcelCOMHandler),
    ],
)
def test_fake_has_same_parameters_as_real(fake, real) -> None:
    """代わりの引数が本物とずれると、レシピを写しても動かない。"""
    names = [name for name in vars(fake) if not name.startswith("_") and callable(vars(fake)[name])]

    assert names
    assert {name: _parameters(getattr(fake, name)) for name in names} == {
        name: _parameters(getattr(real, name)) for name in names
    }


def test_fake_read_report_has_same_parameters_as_real() -> None:
    assert _parameters(sample_data.fake_read_report) == _parameters(read_report)
