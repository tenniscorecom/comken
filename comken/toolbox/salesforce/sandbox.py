"""comken/toolbox/salesforce/sandbox.py — 本番の組織クラスから、サンドボックス用のクラスを作る。

本番とサンドボックスのクラスを手で 2 つ書くと、その組織でしか通じない設定（レポート ID・
オブジェクトの API 参照名など）を 2 か所に書くことになる。サンドボックスは本番のクラスを継承し、
接続先と認証情報の名前だけを差し替えたクラスとして、ここで作る（API 側・ブラウザ側で共通）。

利用側は ``Solution(sandbox=True)`` と書く。このモジュールを直接使うのは組織クラスの土台だけ。
"""

from collections.abc import Mapping
from typing import cast

# 本番のクラス → 作ったサンドボックス用のクラス。同じ組織には毎回同じクラスを返すため
_SANDBOX_CLASSES: dict[type, type] = {}


def sandbox_class_of[C](production: type[C], attributes: Mapping[str, object]) -> type[C]:
    """``production`` を継承し、``attributes`` だけを差し替えたサンドボックス用のクラスを返す。

    クラス名は ``<本番のクラス名>Sandbox``。同じ組織には同じクラスを返す（2 回目からは作らない）。
    ``__module__`` は本番のクラスと同じにする
    （comken 配下の組織クラスかどうかの判定を変えないため）。

    Args:
        production: 本番の組織クラス。
        attributes: 差し替えるクラス定数（接続先・認証情報の名前など）。
    """
    if production not in _SANDBOX_CLASSES:
        _SANDBOX_CLASSES[production] = type(
            f"{production.__name__}Sandbox",
            (production,),
            {
                "__module__": production.__module__,
                "__qualname__": f"{production.__qualname__}Sandbox",
                "IS_SANDBOX": True,
                **attributes,
            },
        )
    return cast("type[C]", _SANDBOX_CLASSES[production])
