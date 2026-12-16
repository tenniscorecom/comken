r"""サンプル: Box にログインして、ファイルをフォルダへ置く。

ログイン → 置き場所のフォルダをたどる（無ければ作る）→ アップロード → 置けたか確かめる、まで。
API は使わず、Edge の画面を操作する。

- **ログイン**: 「サインインで続行」を押すところまで自動。2段階認証は、開いた Edge で人が承認する
  （最大 10 分待つ）。ログイン状態は PROFILE_FOLDER に残るので、次からは承認なしで進むことが多い。
- **上書き**: 同じ名前のファイルがあれば、Box が新しいバージョンにする（前の版は Box に残る）。

事前準備:
    Microsoft Edge が入った Windows PC で、下の UPLOAD_PATH と DESTINATION を実際のものに変える。
    最初は、消えてもよいファイルとテスト用のフォルダで試す。

実行方法:
    リポジトリのルートで python -m examples.advanced.box_upload.run
"""

import logging
from pathlib import Path

from comken.core.logger import setup_local_logging
from comken.exceptions import BrowserError
from comken.toolbox.browser import BrowserOptions
from comken.toolbox.browser.sites.box import Box

# 置くファイル
UPLOAD_PATH = Path(r"C:\作業\報告.xlsx")
# 置き場所。「すべてのファイル」から順にたどるフォルダ名。無いフォルダは作られる
DESTINATION = ["テスト", "2026年"]
# ログイン状態を残すフォルダ。本人のログインが入るので、共有フォルダには置かない
PROFILE_FOLDER = Path(r"C:\作業\box_profile")

logger = logging.getLogger(__name__)


class MyBoxOptions(BrowserOptions):
    """ログイン状態を残す設定。2段階認証を人が承認するので、HEADLESS（画面なし）にはしない。"""

    PROFILE_ROOT = PROFILE_FOLDER


class MyBox(Box):
    """このサンプル用の Box。"""

    # comken の Box と別の名前にし、OWNER（プロジェクト名 / 担当者）を書く。無いと起動時に止まる
    NAME = "my_box"
    OWNER = "examples / box_upload"
    OPTIONS = MyBoxOptions
    # 会社専用の URL で Box を開いているときは、次の行を使う
    # BASE_URL = "https://会社名.app.box.com"


def main() -> None:
    """Box にログインし、ファイルを 1 つ置く。"""
    setup_local_logging()

    with MyBox() as box:
        box.login()
        item = box.upload(UPLOAD_PATH, DESTINATION)
        # 画面を開き直しても一覧にあることを確かめる
        folder = box.go_folder()
        for name in DESTINATION:
            folder = folder.open_folder(name)
        if folder.find(item.name) is None:
            raise BrowserError(f"アップロードしたファイルが一覧にありません: {item.name}")
    logger.info("Box に置きました: %s（ID: %s）", item.name, item.id)


if __name__ == "__main__":
    main()
