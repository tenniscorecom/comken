# サイト雛形（ブラウザ操作）

ブラウザで操作する社内システムを1つ作るための雛形。
`sample_site/` をプロジェクトの `src/sites/` へコピーして、`# ★書き換える:` の行だけ直すと
1サイト分ができる。全体の考え方は `docs/機能/browser.md` の
「新しい社内システムを追加する手順」を参照。

## コピーのしかた（5手順）

1. **フォルダを置く** — `sample_site/` を `src/sites/<サイト名>/` へコピーする
   （例: `src/sites/sample_site/` → `src/sites/kintai/`）。
   `src/sites/` が無ければ作り、`__init__.py` も置いておく。
2. **import パスを直す** — フォルダ名を変えたので、`src.sites.sample_site` と
   書いた import を `src.sites.<サイト名>` に直す（★）。
3. **サイトの値を書く** — クラス名・`NAME`・`BASE_URL`・`OWNER` を書く（★）。
4. **画面を合わせる** — `Locator` のセレクターを実際の画面に合わせて直す（★）。
5. **認証情報を登録して動かす** — パスワードは `Credentials` から読む。
   `python -m comken cred gui` で `username` / `password` を登録してから実行する。

## 書き換える場所の一覧

`# ★書き換える:` を付けた行が下の表に対応している。**表に無い行は書き換えなくてよい。**

| ファイル | ★書き換える |
|---|---|
| `sample_site/__init__.py` | ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す） |
| `sample_site/site.py` | ★書き換える: サイトクラスの名前（SampleSite を実際のサイト名に直す。例: Kintai） |
| `sample_site/site.py` | ★書き換える: セッション名 NAME（英数字とアンダースコアだけ使う） |
| `sample_site/site.py` | ★書き換える: サイトの入口 URL（社内システムの実 URL に直す） |
| `sample_site/site.py` | ★書き換える: 持ち主 OWNER（プロジェクト名 / 担当者） |
| `sample_site/site.py` | ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す） |
| `sample_site/pages/sample_page.py` | ★書き換える: エラー表示のセレクター（サイト全体で共通する表示。実際の画面に合わせて直す） |
| `sample_site/pages/login_page.py` | ★書き換える: ログイン画面の URL（サイトごとのパスに直す） |
| `sample_site/pages/login_page.py` | ★書き換える: 入力欄とログインボタンのセレクター（実際の画面に合わせて直す） |
| `sample_site/pages/login_page.py` | ★書き換える: 認証情報のサイト名（python -m comken cred gui で登録した名前にする） |
| `sample_site/pages/login_page.py` | ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す） |
| `sample_site/pages/home_page.py` | ★書き換える: 一覧表とダウンロードボタンのセレクター（実際の画面に合わせて直す） |
| `sample_site/pages/home_page.py` | ★書き換える: import パス（このファイル中の src.sites.sample_site を実際のサイト名に直す） |

## 使う側（書き換え後）

```python
import logging

from src.sites.kintai import Kintai

logger = logging.getLogger(__name__)

with Kintai() as site:
    home = site.go_login().login()
    logger.info("1 件目: %s", home.get_first_name())
```

`with` を抜けるとブラウザは自動で閉じる。抜けたあとに持ち出すのは取得した値だけにする。
