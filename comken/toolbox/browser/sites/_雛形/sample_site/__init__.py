"""sample_site/__init__.py — 1サイト分のクラス。

このフォルダが「1つの社内システム」に対応する。フォルダ名をサイト名に
変えたら、中の import パスも合わせて直す。

``SampleSite`` の本体は ``site.py`` に置く。利用側は

    from src.sites.sample_site import SampleSite

で直接取り出せる（``.site`` の中まで降りなくて良い）。
"""

# ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す）
from src.sites.sample_site.site import SampleSite

__all__ = ["SampleSite"]
