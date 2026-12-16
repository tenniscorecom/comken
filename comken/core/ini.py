"""comken/core/ini.py — config.ini と state.ini で共通の、ini ファイルの読み方。"""

import configparser


class CaseSensitiveConfigParser(configparser.ConfigParser):
    """キー名を小文字に潰さない ``ConfigParser``。

    ``configparser`` は既定でオプション名を小文字化するため、書かれたとおりの
    綴りを保つには ``optionxform`` を差し替える必要がある。インスタンス属性へ
    ``str`` を代入する慣用句（``cfg.optionxform = str``）は型スタブ上の
    method slot と噛み合わず pyright が誤検知するため、代わりにサブクラスで
    メソッドとして正しくオーバーライドする（``_validate_upper_case`` が
    「大文字で書かれていたか」を判定するのに使う）。
    """

    def optionxform(self, optionstr: str) -> str:
        """オプション名を変換せずそのまま返す（既定の小文字化を無効化する）。"""
        return optionstr
