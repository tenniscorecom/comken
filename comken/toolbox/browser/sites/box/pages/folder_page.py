"""comken/toolbox/browser/sites/box/pages/folder_page.py — Box のフォルダ画面。

Box の一覧は、画面の外の行を HTML から消し、件数が多いとページを分ける。
``items()`` は上から少しずつスクロールし、次のページもたどって、見えた行を集める。

セレクターの根拠は各定数のコメントに書いてある（2026-12-16 に確認）。
「共有フォルダの画面」はログインせずに開ける公開フォルダの実際の HTML、
「Box の配信コード」は app.box.com が読み込む JavaScript のこと。
ログイン後の画面では確かめていない。画面で確かめられていないものは ``# 未確認`` と書いてある。
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlsplit

from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.remote.webelement import WebElement

from comken.exceptions import BrowserError
from comken.toolbox.browser import Locator
from comken.toolbox.browser.sites.box.pages.app_page import AppPage

logger = logging.getLogger(__name__)

# 項目の種類。ファイルかフォルダのどちらか
BoxItemKind = Literal["file", "folder"]


def _item_not_found_error(name: str) -> BrowserError:
    """``BrowserError`` の「その名前の項目が見つからない」文言。"""
    return BrowserError(
        f"フォルダ内に「{name}」が見つかりません。\n"
        "次を確認してください:\n"
        "  1. 名前が大文字小文字・全角半角も含めて一致しているか\n"
        "  2. 開いているフォルダが正しいか（go_folder() の folder_id）\n"
        "  3. 一覧の読み込みが遅くて、まだ表示されていないだけではないか\n"
        "\n対処: 名前か folder_id を確認してから、もう一度実行してください。"
    )


def _duplicate_name_error(name: str, count: int) -> BrowserError:
    """``BrowserError`` の「同じ名前の項目が複数ある」文言。"""
    return BrowserError(
        f"フォルダ内に「{name}」が {count} 件あります。"
        "どれを指すか決められないため、処理を止めます。\n"
        "次を確認してください:\n"
        "  1. 本当に同じ名前のファイル／フォルダが複数あるか\n"
        "  2. 別のフォルダを見ていないか（go_folder() の folder_id）\n"
        "\n対処: フォルダを整理するか、項目の ID（BoxItem.id）を見て個別に操作してください。"
    )


def _not_a_file_error(name: str) -> BrowserError:
    """``BrowserError`` の「その項目はファイルではない」文言。"""
    return BrowserError(
        f"「{name}」はファイルではありません（フォルダです）。\n"
        "ダウンロードはファイルにだけできます。\n"
        "\n対処: ダウンロードしたいファイルの名前を確認してください。"
    )


def _not_a_folder_error(name: str) -> BrowserError:
    """``BrowserError`` の「その項目はフォルダではない」文言。"""
    return BrowserError(
        f"「{name}」はフォルダではありません（ファイルです）。\n"
        "フォルダを開く操作はフォルダにだけできます。\n"
        "\n対処: 開きたいフォルダの名前を確認してください。"
    )


def _same_name_file_error(name: str) -> BrowserError:
    """``BrowserError`` の「同名のファイルが既にあってフォルダを作れない」文言。"""
    return BrowserError(
        f"「{name}」という名前のファイルが既に存在します。\n"
        "既存ファイルと同じ名前のフォルダは作りません（どちらを使うか決められないため）。\n"
        "次を確認してください:\n"
        "  1. 作りたいフォルダの名前が既存ファイルと違っているか\n"
        "  2. 既存ファイルをゴミ箱へ入れてから作り直したいか\n"
        "\n対処: 別の名前で作り直すか、既存ファイルを削除してから実行してください。"
    )


def upload_source_not_found_error(path: Path) -> BrowserError:
    """``BrowserError`` の「アップロードするファイルが無い」文言。

    ``Box.upload()`` も、フォルダを作り始める前に同じ確認をするので公開している。
    """
    return BrowserError(
        f"アップロードするファイルが見つかりません: {path}\n"
        "次を確認してください:\n"
        "  1. パスが正しいか（相対パスは実行中の作業フォルダからの相対）\n"
        "  2. ファイルが別のPC・共有フォルダ側に無いか\n"
        "\n対処: パスを確認してから、もう一度実行してください。"
    )


def _item_not_appeared_error(name: str, timeout: float) -> BrowserError:
    """``BrowserError`` の「操作した項目が一覧に現れない」文言。"""
    return BrowserError(
        f"「{name}」が一覧に現れませんでした（{timeout:.0f} 秒待ちました）。\n"
        "次を確認してください:\n"
        "  1. Box 側の処理が途中で止まっていないか（容量・権限・同名ファイル）\n"
        "  2. 操作したフォルダが今開いているフォルダと同じか\n"
        "\n対処: もう一度実行してください。"
    )


def _row_not_found_error(name: str) -> BrowserError:
    """``BrowserError`` の「その項目の行が見つからない」文言。"""
    return BrowserError(
        f"「{name}」の行が見つかりません。\n"
        "次を確認してください:\n"
        "  1. 一覧が読み込み直中で、行がまだ描画されていないだけではないか\n"
        "  2. 一覧の表示方法（表・タイル）が変わっただけではないか\n"
        "\n対処: もう一度実行してください。"
    )


def _destination_not_found_error(name: str, destination: Sequence[str]) -> BrowserError:
    """``BrowserError`` の「移動先のフォルダが移動ダイアログに無い」文言。"""
    path = " / ".join(destination)
    return BrowserError(
        f"移動先のフォルダ「{name}」が移動ダイアログに見つかりません（移動先: {path}）。\n"
        "次を確認してください:\n"
        "  1. 移動先は「すべてのファイル」から順にたどるフォルダ名の並びになっているか\n"
        "  2. 名前が大文字小文字・全角半角も含めて一致しているか\n"
        "  3. そのフォルダに、移動できる権限があるか\n"
        "\n対処: 移動先を確認してから、もう一度実行してください（項目は移動していません）。"
    )


def _item_not_gone_error(name: str, timeout: float) -> BrowserError:
    """``BrowserError`` の「移動した項目が一覧から消えない」文言。"""
    return BrowserError(
        f"「{name}」が一覧から消えませんでした（{timeout:.0f} 秒待ちました）。\n"
        "移動が終わっていないか、Box に断られた可能性があります。\n"
        "次を確認してください:\n"
        "  1. 画面にエラーの表示が出ていないか（権限・同名の項目）\n"
        "  2. 移動先のフォルダに項目が入っていないか\n"
        "\n対処: Box の画面で移動できたかを確かめてから、必要ならもう一度実行してください。"
    )


# 項目リンクの href から id と種類を取り出す正規表現。
# Box の項目 URL は /file/{id} と /folder/{id}（id は数字）。
# /files/0 のように数えられない部分や /folder/ だけのものは拾わない
_ITEM_HREF_PATTERN = re.compile(r"/(?P<kind>file|folder)/(?P<id>\d+)(?:[/?#]|$)")

# 読み込み・出現待ちの合間に状態を確かめる間隔（秒）
_POLL_INTERVAL_SECONDS = 0.5

# 一覧が描かれるまでの待ち時間（秒）
_LIST_LOAD_TIMEOUT_SECONDS = 30

# 下までスクロールしたとみなす、動かなかった連続回数（遅れて読み込まれる行を待つため）
_LIST_END_CHECKS = 2

# 一覧のスクロール。ページ全体ではなく、一覧を囲む枠がスクロールする画面がある
_FIND_LIST_SCROLLER = """
let scroller = document.querySelector("div[data-item-index]");
while (scroller && !(scroller.scrollHeight > scroller.clientHeight
        && /auto|scroll/.test(getComputedStyle(scroller).overflowY))) {
    scroller = scroller.parentElement;
}
scroller = scroller || document.scrollingElement;
"""
_SCROLL_LIST_TOP_SCRIPT = _FIND_LIST_SCROLLER + "scroller.scrollTop = 0;"
# 少し重ねて進み、動いたかどうかを返す
_SCROLL_LIST_NEXT_SCRIPT = (
    _FIND_LIST_SCROLLER
    + """
const before = scroller.scrollTop;
scroller.scrollTop = before + scroller.clientHeight * 0.8;
return scroller.scrollTop > before;
"""
)

# 操作した項目が一覧に現れるまでの待ち時間（秒）
_ITEM_APPEAR_TIMEOUT_SECONDS = 60

# アップロードが終わるまでの待ち時間（秒）。大きいファイルもあるので長めにとる
_UPLOAD_TIMEOUT_SECONDS = 600

# アップロードのメニューを押してから、ファイルを受け付けるようになるまでの待ち時間（秒）
_UPLOAD_READY_TIMEOUT_SECONDS = 30

# Windows のファイル選択ダイアログを開かせず、Box が開こうとしたことだけを記録する。
# ダイアログは Selenium から閉じられず、開くとそこで止まるため
_BLOCK_FILE_DIALOG_SCRIPT = """
window.comkenFileDialogRequested = false;
if (!window.comkenFileDialogBlocked) {
    const originalClick = HTMLInputElement.prototype.click;
    HTMLInputElement.prototype.click = function () {
        if (this.type === "file") {
            window.comkenFileDialogRequested = true;
        } else {
            originalClick.call(this);
        }
    };
    window.comkenFileDialogBlocked = true;
}
"""
_FILE_DIALOG_REQUESTED_SCRIPT = "return window.comkenFileDialogRequested === true;"

# 移動ダイアログで、開いたフォルダの中身が出るまでの待ち時間（秒）
_DIALOG_FOLDER_TIMEOUT_SECONDS = 30


def _page_not_turned_error() -> BrowserError:
    """一覧のページを移れなかった。"""
    return BrowserError(
        f"{_LIST_LOAD_TIMEOUT_SECONDS} 秒待ちましたが、Box の一覧のページが切り替わりませんでした。"
        "\n対処: ネットワークを確かめてから、もう一度実行してください。"
    )


def _upload_not_ready_error() -> BrowserError:
    """アップロードのメニューを押しても、ファイルを受け付ける状態にならない。"""
    return BrowserError(
        "Box のアップロードのメニューからファイルを選べる状態になりませんでした。\n"
        "次を確認してください:\n"
        "  - このフォルダにアップロードする権限があるか\n"
        "  - Box の画面が変わっていないか（FolderPage の UPLOAD_BTN / UPLOAD_MENU_ITEM）"
        "\n対処: 画面でアップロードできるか確かめてから、もう一度実行してください"
        "（ファイルは送っていません）。"
    )


def _upload_failed_error(name: str, status: str) -> BrowserError:
    """Box がアップロードを失敗と表示した。"""
    return BrowserError(
        f"Box へのアップロードに失敗しました: {name}（Box の表示: {status}）"
        "\n対処: 権限・空き容量・ファイルの大きさを確かめてから、もう一度実行してください。"
    )


def _upload_not_finished_error(name: str, timeout: float) -> BrowserError:
    """アップロードの完了を確かめられないまま時間切れになった。"""
    return BrowserError(
        f"{timeout:.0f} 秒待ちましたが、アップロードの完了を確認できませんでした: {name}\n"
        "次を確認してください:\n"
        "  - ネットワークが遅くないか、ファイルが大きすぎないか\n"
        "  - Box の画面が変わっていないか（FolderPage の UPLOAD_ROWS）"
        "\n対処: Box でファイルのバージョン履歴を見て、届いているか確かめてください。"
    )


@dataclass(frozen=True)
class BoxItem:
    """Box 上の 1 つのファイル／フォルダ。

    Attributes:
        id: Box が振り付けた ID。リンクの href（/file/{id} / /folder/{id}）から取る。
        name: 表示されている名前。
        kind: ファイルかフォルダか。
    """

    id: str
    name: str
    kind: BoxItemKind


class FolderPage(AppPage):
    """Box のフォルダ画面（/folder/{id}）。

    一覧の中身を読む操作（``items`` / ``find``）と、
    ファイル・フォルダに対する操作（``upload`` / ``create_folder`` /
    ``download`` / ``delete`` / ``move`` / ``open_folder``）を持つ。
    """

    PATH = "/folder"

    # ── セレクター ──
    # 一覧の1行。ID は行の中のリンクから取る
    # 根拠: 共有フォルダの画面
    ROWS = Locator.css("div[data-item-index]")

    # 行の中の項目リンク。class が変わっても拾えるよう、href の形でも探す
    # 根拠: 共有フォルダの画面（``a.item-link``、``data-target-id="ItemList-openItem"``）
    ITEM_LINK = Locator.css("a.item-link, a[href*='/file/'], a[href*='/folder/']")

    # フォルダが空のときの表示
    # 根拠: Box の配信コード（files）
    EMPTY_LIST = Locator.xpath(
        "//*[@data-testid='emptystatearea' or normalize-space(text())='このフォルダは空です']"
    )

    # 前後のページへのリンク。移れないときはリンクではなく、押せないボタンになる
    # 根拠: 共有フォルダの画面
    PREVIOUS_PAGE_LINK = Locator.css("a[data-target-id='IconButton-previousPage']")
    NEXT_PAGE_LINK = Locator.css("a[data-target-id='IconButton-nextPage']")

    # 「新規」ボタン。後ろの class は以前の画面のもの
    # 根拠: 文言は Box の配信コード（日本語）。ボタンの属性は未確認
    NEW_BTN = Locator.xpath(
        "//button[normalize-space()='新規' or normalize-space()='New'"
        " or @aria-label='新規' or @aria-label='New'"
        " or contains(@class, 'create-dropdown-menu-toggle-button')]"
    )

    # 「新規」メニューの中の「フォルダ」
    # 根拠: 文言は Box の配信コード（日本語「フォルダ」「フォルダを作成」）。
    # 「フォルダをアップロード」を押さないよう、完全一致で探す
    NEW_FOLDER_MENU_ITEM = Locator.xpath(
        "//*[@role='menuitem']"
        "[normalize-space()='フォルダ' or normalize-space()='フォルダを作成'"
        " or normalize-space()='新規フォルダ' or normalize-space()='Folder'"
        " or normalize-space()='New Folder' or @aria-label='Create a new Folder']"
    )

    # フォルダ名を入力する欄
    # 根拠: Box の配信コード（create-folder-modal）
    FOLDER_NAME_INPUT = Locator.css("input[name='folder-name']")

    # 「作成」ボタン
    # 根拠: Box の配信コード（create-folder-modal）
    CREATE_FOLDER_BTN = Locator.css("[data-target-id='CreateFolderModalV2-createFolder']")

    # 「アップロード」ボタン。無い画面では「新規」メニューの中にある
    # 根拠: 文言は Box の配信コード（日本語）。ボタンの属性は未確認
    UPLOAD_BTN = Locator.xpath(
        "//button[normalize-space()='アップロード' or normalize-space()='Upload'"
        " or @aria-label='アップロード' or @aria-label='Upload']"
    )

    # メニューの中の「ファイルをアップロード」。後ろの class は以前の画面のもの
    # 根拠: 文言は Box の配信コード（日本語）
    UPLOAD_MENU_ITEM = Locator.xpath(
        "//*[@role='menuitem']"
        "[contains(., 'ファイルをアップロード') or contains(., 'ファイルのアップロード')"
        " or contains(., 'Upload File') or contains(., 'File Upload')]"
        " | //li[contains(@class, 'UploadMenuItem')][1]"
    )

    # アップロードするファイルを受け取る入力欄（画面には見えない）。
    # メニューで「ファイルをアップロード」を選ぶ前に送っても、Box は無視する
    # 根拠: Box の配信コード（uploads-manager-enduser の UploadInput）
    FILE_INPUT = Locator.css("input[data-target-id='UploadInput-selectFiles']")

    # アップロードの進み具合の一覧（画面の隅に出る）の1行。ファイル名と状態が出る
    # 根拠: Box の配信コード（uploads-manager-enduser）
    UPLOAD_ROWS = Locator.css("[data-testid='uploads-manager-item-list'] [role='row']")

    # 行の「…」（その他のオプション）ボタン
    # 根拠: 文言は Box の配信コード（日本語「その他のオプション{項目名}」）
    ROW_MORE_OPTIONS_BTN = Locator.css(
        "button[aria-label*='その他のオプション'],"
        " button[aria-label*='More Options'], button[aria-label*='More options']"
    )

    # 「…」メニューの中の「ごみ箱」「削除」
    # 根拠: 文言は Box の配信コード（日本語）。メニューにどちらが出るかは未確認
    DELETE_MENU_ITEM = Locator.xpath(
        "//*[@role='menuitem']"
        "[normalize-space()='ごみ箱' or normalize-space()='削除'"
        " or normalize-space()='Trash' or normalize-space()='Delete']"
    )

    # 削除確認ダイアログの「OK」（ゴミ箱へ移す）
    # 根拠: Box の配信コード（delete-items-modal）
    CONFIRM_DELETE_BTN = Locator.css("[data-target-id='DeleteItemsModal-deleteItems']")

    # 「…」メニューの中の「移動またはコピー」
    # 根拠: 文言は Box の配信コード（move-copy-modal）
    MOVE_COPY_MENU_ITEM = Locator.xpath(
        "//*[@role='menuitem'][contains(., 'Move or Copy') or contains(., '移動またはコピー')]"
    )

    # 移動ダイアログ（移動先のフォルダを選ぶダイアログ）。以下のダイアログの中の部品は、
    # Box が公開している UI 部品 box/box-ui-elements の features/content-explorer の
    # class 名を根拠にしている。
    # 未確認: Box は移動ダイアログを新旧 2 種類持っていて、設定でどちらかが出る（配信コードの
    # move-copy-modal）。新しい方には対応していない（移動先を選ぶ前にエラーで止まる）。
    # 根拠: src/features/content-explorer/content-explorer-modal/ContentExplorerModal.js
    # （``className={classNames('content-explorer-modal', ...)}``）
    MOVE_DIALOG = Locator.css(".content-explorer-modal")

    # ダイアログのパンくず。先頭が「すべてのファイル」、末尾が今開いているフォルダ。
    # title 属性にフォルダ名が入る。
    # 根拠: src/features/content-explorer/content-explorer/ContentExplorerBreadcrumbs.js
    # （``data-testid="breadcrumb-lnk"``、``title={folder.name}``）
    MOVE_DIALOG_BREADCRUMB = Locator.css(".content-explorer-modal [data-testid='breadcrumb-lnk']")

    # ダイアログの一覧のフォルダ名（押すとそのフォルダを開く）。ファイル名はボタンにならない。
    # 根拠: src/features/content-explorer/item-list/ItemListName.js
    # （フォルダのときだけ ``PlainButton`` に ``className: 'lnk item-list-name'``）
    MOVE_DIALOG_FOLDER = Locator.css(".content-explorer-modal button.item-list-name")

    # ダイアログの「移動」ボタン（今開いているフォルダへ移す）
    # 根拠: src/features/content-explorer/content-explorer/ContentExplorerActionButtons.js
    # （MOVE_COPY のときの ``className="content-explorer-move-button"``）
    MOVE_BTN = Locator.css(".content-explorer-modal button.content-explorer-move-button")

    def items(self) -> list[BoxItem]:
        """表示中のフォルダの中身を、すべてのページ分返す。

        Returns:
            フォルダ内の項目。ファイルもフォルダも ``BoxItem`` で返す。
        """
        items: dict[str, BoxItem] = {}
        for _ in self._walk_list():
            for item in self._read_items():
                items.setdefault(item.id, item)
        return list(items.values())

    def find(self, name: str) -> BoxItem | None:
        """名前が完全一致する項目を返す。見つからなければ ``None``。

        同じ名前が複数あるとどれを指すか決められないため、エラーにする。

        Args:
            name: 完全一致で探す名前。

        Raises:
            BrowserError: 同じ名前の項目が複数ある場合。
        """
        matched = [item for item in self.items() if item.name == name]
        if len(matched) > 1:
            raise _duplicate_name_error(name, len(matched))
        if not matched:
            return None
        return matched[0]

    def upload(self, path: Path) -> BoxItem:
        """ファイルをアップロードして、アップロードした項目を返す。

        同名のファイルが既にあれば、Box が確認なしで新しいバージョンにする
        （旧版は Box の版履歴に残る）。Box が「完了」と表示するまで待つので、
        上書きが届く前に終わったことにはならない。

        Args:
            path: アップロードするローカルファイルのパス。

        Returns:
            アップロード後の項目。

        Raises:
            BrowserError: ファイルが見つからない場合、同名のフォルダや重複があって
                置き先を決められない場合、Box がアップロードを失敗と表示した場合、
                完了を確認できない場合。
        """
        if not path.is_file():
            raise upload_source_not_found_error(path)
        existing = self.find(path.name)
        if existing is not None and existing.kind != "file":
            raise _not_a_file_error(path.name)

        if self.has_element(self.UPLOAD_ROWS):
            # 前のアップロードの「完了」を、今回のものと読み違えないように消す
            self.session.raw.refresh()
        self._open_file_input()
        self.find_element(self.FILE_INPUT).send_keys(str(path.resolve()))
        self._wait_for_upload(path.name)
        return self._wait_for_item(path.name)

    def create_folder(self, name: str) -> BoxItem:
        """フォルダを作る。既に同じ名前のフォルダがあればそれを返す。

        何度呼んでも同じ結果になる（既にあれば、作成操作はしない）。

        Args:
            name: フォルダ名。

        Returns:
            できたフォルダ（既にあった場合は既存のフォルダ）。

        Raises:
            BrowserError: 同名のファイルが既に存在する場合。
        """
        existing = self.find(name)
        if existing is not None:
            if existing.kind != "folder":
                raise _same_name_file_error(name)
            return existing

        self.click(self.NEW_BTN)
        self.click(self.NEW_FOLDER_MENU_ITEM)
        self.input(self.FOLDER_NAME_INPUT, name)
        self.click(self.CREATE_FOLDER_BTN)
        return self._wait_for_item(name)

    def download(self, name: str) -> Path:
        """ファイルをダウンロードし、保存されたファイルのパスを返す。

        Args:
            name: ダウンロードするファイルの名前。

        Returns:
            ダウンロード先（セッションのダウンロードフォルダ）に保存されたパス。

        Raises:
            BrowserError: ファイルが見つからない場合、フォルダだった場合、
                ダウンロードが終わる前に時間切れになった場合。
        """
        item = self.find(name)
        if item is None:
            raise _item_not_found_error(name)
        if item.kind != "file":
            raise _not_a_file_error(name)

        from comken.toolbox.browser.sites.box.pages.file_page import FilePage

        return self.to(FilePage).go(f"/file/{item.id}").download()

    def delete(self, name: str) -> None:
        """その項目をゴミ箱へ移す（完全削除はしない）。

        行の「…」メニューから削除を選び、確認ダイアログの「OK」を押す。
        Box 側はゴミ箱へ移すだけなので、誤操作しても元に戻せる。

        Args:
            name: ゴミ箱へ移す項目の名前。

        Raises:
            BrowserError: 項目が見つからない場合。
        """
        item = self.find(name)
        if item is None:
            raise _item_not_found_error(name)

        self._open_item_menu(item)
        self.click(self.DELETE_MENU_ITEM)
        self.click(self.CONFIRM_DELETE_BTN)

    def move(self, name: str, destination: Sequence[str]) -> None:
        """項目を別のフォルダへ移す（コピーはしない）。

        行の「…」メニューから「移動またはコピー」を開き、ダイアログで
        「すべてのファイル」から ``destination`` のフォルダを順に開いて「移動」を押す。
        移した項目が今のフォルダの一覧から消えるまで待つ。

        Args:
            name: 移す項目の名前。
            destination: 移動先を「すべてのファイル」から順にたどるフォルダ名の並び
                （例: ``["2026年", "12月"]``）。空なら「すべてのファイル」の直下へ移す。

        Raises:
            BrowserError: 項目が見つからない場合、移動先のフォルダがダイアログに無い場合
                （このときは移動しない）、移した項目が一覧から消えない場合。
        """
        item = self.find(name)
        if item is None:
            raise _item_not_found_error(name)

        self._open_item_menu(item)
        self.click(self.MOVE_COPY_MENU_ITEM)
        self.wait_visible(self.MOVE_DIALOG)
        # ダイアログは今のフォルダを開いた状態で出るので、「すべてのファイル」から開き直す
        self.click(self.MOVE_DIALOG_BREADCRUMB)
        for folder_name in destination:
            self._wait_for_dialog_folder(folder_name, destination).click()
        if destination:
            self._wait_for_dialog_opened(destination[-1], destination)
        self.click(self.MOVE_BTN)
        self._wait_for_item_gone(name)

    def open_folder(self, name: str) -> FolderPage:
        """子フォルダの画面へ移る。

        Args:
            name: 開くフォルダの名前。

        Returns:
            開いたフォルダの画面。

        Raises:
            BrowserError: フォルダが見つからない場合、ファイルだった場合。
        """
        item = self.find(name)
        if item is None:
            raise _item_not_found_error(name)
        if item.kind != "folder":
            raise _not_a_folder_error(name)
        return self.to(FolderPage).go(f"/folder/{item.id}")

    def _walk_list(self) -> Iterator[None]:
        """一覧を最初のページの上から最後まで動かし、止まるたびに yield する。

        途中でやめれば、そのときに見えている行を操作できる。
        """
        driver = self.session.raw
        self._wait_for_list()
        while self._turn_page(self.PREVIOUS_PAGE_LINK):
            pass
        while True:
            driver.execute_script(_SCROLL_LIST_TOP_SCRIPT)
            time.sleep(_POLL_INTERVAL_SECONDS)
            end_count = 0
            while end_count < _LIST_END_CHECKS:
                yield
                moved = driver.execute_script(_SCROLL_LIST_NEXT_SCRIPT)
                end_count = 0 if moved else end_count + 1
                time.sleep(_POLL_INTERVAL_SECONDS)
            yield
            if not self._turn_page(self.NEXT_PAGE_LINK):
                return

    def _wait_for_list(self) -> None:
        """一覧か「空です」の表示が出るまで待つ（描かれる前に空と判断しないため）。"""
        deadline = time.monotonic() + _LIST_LOAD_TIMEOUT_SECONDS
        while not (self.has_element(self.ROWS) or self.has_element(self.EMPTY_LIST)):
            if time.monotonic() >= deadline:
                logger.warning("Boxの一覧が表示されないため、空のフォルダとして扱います")
                return
            time.sleep(_POLL_INTERVAL_SECONDS)

    def _turn_page(self, link: Locator) -> bool:
        """前後のページへ移る。移れるページが無ければ何もせず False を返す。"""
        if not self.has_element(link):
            return False
        url = self.session.raw.current_url
        before = self._read_items()
        self.click(link)
        deadline = time.monotonic() + _LIST_LOAD_TIMEOUT_SECONDS
        while self.session.raw.current_url == url or self._read_items() in ([], before):
            if time.monotonic() >= deadline:
                raise _page_not_turned_error()
            time.sleep(_POLL_INTERVAL_SECONDS)
        return True

    def _read_items(self) -> list[BoxItem]:
        """今 HTML にある行の項目を読み取る（スクロールはしない）。"""
        while True:
            try:
                return self._parse_rows()
            except StaleElementReferenceException:
                # 読んでいる途中で一覧が描き直されたので、最初から読み直す
                logger.debug("Boxの一覧を読み直します")

    def _parse_rows(self) -> list[BoxItem]:
        """行のリンクから項目を作る。"""
        result = []
        for row in self.session.raw.find_elements(*self.ROWS):
            for link in row.find_elements(*self.ITEM_LINK):
                parsed = _parse_item_href(link.get_attribute("href") or "")
                if parsed is None:
                    # Box の項目では無いリンク（共有リンク等）は無視する
                    continue
                item_id, kind = parsed
                result.append(BoxItem(id=item_id, name=link.text.strip(), kind=kind))
        return result

    def _find_row(self, item: BoxItem) -> WebElement:
        """指定の項目の行が見えるところまで一覧を動かして、その行を返す。"""
        for _ in self._walk_list():
            for row in self.session.raw.find_elements(*self.ROWS):
                for link in row.find_elements(*self.ITEM_LINK):
                    parsed = _parse_item_href(link.get_attribute("href") or "")
                    if parsed is not None and parsed[0] == item.id:
                        return row
        raise _row_not_found_error(item.name)

    def _open_item_menu(self, item: BoxItem) -> None:
        """項目の行の「…」メニューを開く。"""
        row = self._find_row(item)
        # 「…」は行にマウスを乗せるまで出ないことがある
        ActionChains(self.session.raw).move_to_element(row).perform()
        row.find_element(*self.ROW_MORE_OPTIONS_BTN).click()

    def _open_file_input(self) -> None:
        """「ファイルをアップロード」を選び、Box がファイルを受け付ける状態にする。"""
        driver = self.session.raw
        driver.execute_script(_BLOCK_FILE_DIALOG_SCRIPT)
        deadline = time.monotonic() + _UPLOAD_READY_TIMEOUT_SECONDS
        while not (self.has_element(self.UPLOAD_BTN) or self.has_element(self.NEW_BTN)):
            if time.monotonic() >= deadline:
                raise _upload_not_ready_error()
            time.sleep(_POLL_INTERVAL_SECONDS)
        self.click(self.UPLOAD_BTN if self.has_element(self.UPLOAD_BTN) else self.NEW_BTN)

        menu_clicked = False
        while not driver.execute_script(_FILE_DIALOG_REQUESTED_SCRIPT):
            if not menu_clicked and self.has_element(self.UPLOAD_MENU_ITEM):
                self.click(self.UPLOAD_MENU_ITEM)
                menu_clicked = True
                continue
            if time.monotonic() >= deadline:
                raise _upload_not_ready_error()
            time.sleep(_POLL_INTERVAL_SECONDS)

    def _wait_for_upload(self, name: str) -> None:
        """Box がそのファイルを「完了」と表示するまで待つ。"""
        deadline = time.monotonic() + _UPLOAD_TIMEOUT_SECONDS
        while True:
            status = self._upload_status(name)
            if status.startswith(("完了", "Completed")):
                logger.info("Boxへのアップロードが終わりました: %s（%s）", name, status)
                return
            if status.startswith(("エラー", "Error", "キャンセル", "Canceled")):
                raise _upload_failed_error(name, status)
            if time.monotonic() >= deadline:
                raise _upload_not_finished_error(name, _UPLOAD_TIMEOUT_SECONDS)
            time.sleep(_POLL_INTERVAL_SECONDS)

    def _upload_status(self, name: str) -> str:
        """アップロードの一覧に出ている、そのファイルの状態を返す（まだ出ていなければ空）。"""
        try:
            for row in self.session.raw.find_elements(*self.UPLOAD_ROWS):
                # 1 行目がファイル名、2 行目からが状態（例: 「完了」「· バージョン2」）
                row_name, _, status = row.text.strip().partition("\n")
                if row_name.strip() == name:
                    return " ".join(status.split())
        except StaleElementReferenceException:
            # 進み具合の表示が書き換わった瞬間に読んだだけなので、次の確認で読み直す
            logger.debug("アップロードの状態を読み直します: %s", name)
        return ""

    def _wait_for_dialog_folder(self, name: str, destination: Sequence[str]) -> WebElement:
        """移動ダイアログの一覧に、その名前のフォルダが出るまで待って返す。"""
        deadline = time.monotonic() + _DIALOG_FOLDER_TIMEOUT_SECONDS
        while True:
            for button in self.find_elements(self.MOVE_DIALOG_FOLDER):
                if button.text.strip() == name:
                    return button
            if time.monotonic() >= deadline:
                raise _destination_not_found_error(name, destination)
            time.sleep(_POLL_INTERVAL_SECONDS)

    def _wait_for_dialog_opened(self, name: str, destination: Sequence[str]) -> None:
        """移動ダイアログで、そのフォルダが開かれる（パンくずの末尾になる）まで待つ。

        開く前に「移動」を押すと、1 つ手前のフォルダへ移ってしまうため。
        """
        deadline = time.monotonic() + _DIALOG_FOLDER_TIMEOUT_SECONDS
        while True:
            crumbs = self.find_elements(self.MOVE_DIALOG_BREADCRUMB)
            if crumbs and crumbs[-1].get_attribute("title") == name:
                return
            if time.monotonic() >= deadline:
                raise _destination_not_found_error(name, destination)
            time.sleep(_POLL_INTERVAL_SECONDS)

    def _wait_for_item_gone(self, name: str) -> None:
        """指定の名前が一覧から消えるまで待つ。"""
        deadline = time.monotonic() + _ITEM_APPEAR_TIMEOUT_SECONDS
        while any(item.name == name for item in self.items()):
            if time.monotonic() >= deadline:
                raise _item_not_gone_error(name, _ITEM_APPEAR_TIMEOUT_SECONDS)
            time.sleep(_POLL_INTERVAL_SECONDS)

    def _wait_for_item(
        self,
        name: str,
        timeout: float = _ITEM_APPEAR_TIMEOUT_SECONDS,
    ) -> BoxItem:
        """指定の名前が一覧に現れるまで待って、項目を返す。"""
        deadline = time.monotonic() + timeout
        while True:
            for item in self.items():
                if item.name == name:
                    return item
            if time.monotonic() >= deadline:
                raise _item_not_appeared_error(name, timeout)
            time.sleep(_POLL_INTERVAL_SECONDS)


def _parse_item_href(href: str) -> tuple[str, BoxItemKind] | None:
    """リンクの href から Box の項目（id と種類）を取り出す。

    項目リンクでなければ ``None`` を返す（Box の項目では無いリンクを
    無視するために使う）。

    Args:
        href: リンクの href。相対でも絶対でもよい。

    Returns:
        ``(id, 種類)``。項目リンクでなければ ``None``。
    """
    parts = urlsplit(href)
    for candidate in (parts.path, parts.fragment):
        match = _ITEM_HREF_PATTERN.search(candidate)
        if match is None:
            continue
        return match.group("id"), cast(BoxItemKind, match.group("kind"))
    return None
