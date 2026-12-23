# comken 設計書

comken の**今の設計**を書く。理由・却下した案は [HISTORY.md](HISTORY.md)、使い方は [`機能/`](機能/)、
引数・戻り値・例外は docstring、書き方の決まりは [CONVENTIONS_COMMON.md](CONVENTIONS_COMMON.md)（入口）にある。

## 1. 基本方針

| 方針 | 内容 |
|---|---|
| 可読性最優先 | 短く賢いコードより、半年後に読めるコード。bool 引数よりメソッド名で意味を表す |
| 非エンジニア協業前提 | エラーメッセージに対処法を含める。設定値は config.ini で管理する |
| オフライン環境で動く | 社内 BO 環境では pip が使えない。依存は最小限にし、標準ライブラリを優先する |
| 失敗は早く・明確に | 必要なファイルが無ければすぐ例外。エラーを握りつぶさない |
| YAGNI | 3 か所で同じ処理が出るまで共通化しない |

## 2. レイヤー構成

| 層 | 役割 | 置き場 |
|---|---|---|
| services | core / toolbox を組み合わせて、まとまった業務処理を実現する | `comken/services/` |
| toolbox | 外にあるもの（Excel・CSV・ブラウザ・Salesforce など）を触る道具 | `comken/toolbox/` |
| core | 外を触らない部品 | `comken/core/` |
| 直下 | 何にも依存しない共通語彙（例外・実行モード） | `comken/exceptions/`・`comken/runtime.py` |

```mermaid
flowchart TD
    project["利用プロジェクト"] --> services
    project --> toolbox
    services --> toolbox --> core --> root["直下（exceptions・runtime）"]
```

- **import は上から下へだけ。** 矢印をたどった先の層は、どれも import してよい
- `tests/test_layers.py` が逆向きの import を止める。同じ層どうしは、要るものだけをテストの `ALLOWED_SAME_LAYER` に書く。
  書き足す前に、本当に必要な依存かを考える
- **services に、データを取りに行く処理は置かない。** 置くのは、複数のプロジェクトが同じ履歴を矛盾なく使うための部分
  （読み書き・列・ロック・置き場所）だけ。取りに行く処理は各プロジェクトの仕事で、両方にあると片方だけ古くなる
- `utils` / `common` / `helpers` / `misc` のような曖昧な名前のフォルダを作らない
- 外部ライブラリに依存するフォルダは、import したときに対処法つきのエラーを出す。使わなければ影響しない

## 3. 公開 API の階層

1. **`from comken import ...`** — 何をするプロジェクトでも使う土台。まずここを見る
2. **そこに無いもの** — `__all__` で公開している、いちばん浅いパッケージから取る（`from comken.core.table import Table`、`from comken.toolbox.excel import Excel`）

- 同じ名前を 2 か所から取れる形にしない
- **公開するかは、ディレクトリ名でなく `__all__` で決める。** 公開の方針を変えても、ファイルが動かず import が壊れない
- ライブラリの中では、定義しているモジュールまで書く（`from comken.core.files.ops import project_dir`）。`__init__.py` を経由すると循環しやすい
- 直下に足す基準は「Excel を使わないプロジェクトも通るか」
- 基底クラスや内部の部品は、どの `__all__` にも載せない
- 正本は `tests/test_facade.py`。名前の一覧はこの文書に書かない

## 4. 設定と実行モード

| ファイル | 書く人 | 中身 |
|---|---|---|
| `config.ini` | 人 | 非エンジニアが変える値だけ（[規約 5 章](CONVENTIONS.md#5-configini-の書き方)） |
| `state.ini` | プログラム | 前回の処理位置など。分けておくと、人の設定をプログラムが上書きしない |
| DPAPI（`comken.toolbox.credentials`） | 人・プログラム | パスワード・トークン。config.ini にも git にも書かない |

- `config.ini` が無ければ、`config.ini.example` からコピーして `ConfigError` で止める。次の実行から動く
- 必須項目を事前に確かめる API は無い。参照した時点で `ConfigKeyNotFoundError` になる
- 小文字の混じったセクション名・キー名は、読み込みで止める
- 壊れた `state.ini` は `StateError` で止める（続きからの再開が、黙って失敗しないように）

**実行モードは `with` だけで切り替える。**

| モード | 動き |
|---|---|
| `with dry_run():` | 書き込み・送信・コミットを飛ばす。`state.ini` も書き換えない |
| `with debug():` | `@measure` の開始・完了・中断を DEBUG で出す |

**`@measure` を付けるのは、外部（ネットワーク・ディスク・別アプリ）を待つものだけ。** どの処理で止まったかを後から知るためのもので、
計算には付けない。引数と戻り値は出さない（トークンがログに載るため）。ジェネレータにも付けられる（最初の 1 件を取り出すときに「開始」が出る）。

## 5. 例外体系

すべて `ComkenError` を基底にする。`except ComkenError` で、ライブラリのエラーをまとめて受けられる。

- `ExcelError` / `CSVError` / `SalesforceError` などは**カテゴリ**。メッセージをつけて、そのまま送出してよい
- **個別の例外は、呼び出し側が型で処理を変えるときだけ作る**
- `ComkenFileNotFoundError` は標準の `FileNotFoundError` も継承する。`ExcelError` などの配下ではない
- メッセージに「何が・どこで・どうすればよいか」を書く。行ごとの処理なら行番号も入れる
- 素の `ValueError` / `Exception` を投げない。`except: pass` を書かない
- 足すときは `comken/exceptions/__init__.py` の `__all__` に入れ、docstring に「対処:」を書く（書き忘れると `ERRORS.md` の生成が止まる）

一覧の正本は [ERRORS.md](ERRORS.md) と `comken/exceptions/__init__.py`。ここには書かない。

## 6. Excel の設計方針

VBA の業務を置き換えるのが主な用途なので、VBA と共存する形にしている。使い方は [excel.md](機能/excel.md)。

- ふだんは openpyxl。マクロ・パスワード付き保存・Power Query は COM（`ExcelCOMHandler`）
- 数式は自動で入れない。未計算の数式を読むときだけ、COM に切り替える。COM を呼ぶ処理は `toolbox/windows` に集める
- シートへの操作は `Sheet`、ブックへの操作は `Excel` に置く
- 表は定義を壊さず、中のデータだけを書き換える
- 表どうしの転記は `Table.transfer_from()` に統一する。形式ごとの転記クラスは作らない
- 列定義を集めた「表駆動の設定」は comken に置かない（利用側のプロジェクトにある）
- **ほかの PC が同じブックを更新しても検出しない。** ローカルコピーを開いている間の変更は上書きされる。
  複数の PC で同時に更新するなら、プロジェクト側で排他制御を用意する

| `toolbox/excel/` | 役割 |
|---|---|
| `workbook.py` | `Excel`。開く・保存・作業コピー・COM への切り替え |
| `computed.py` | 数式の計算結果を読む（内部用） |
| `sheet.py` | `Sheet`。セルの操作、テーブルの取得と作成 |
| `table.py` | `ExcelTable`。テーブルの読み書き |
| `table_validation.py` | テーブルにする前の検証 |
| `colors.py` | `Color` |

## 7. Outlook / Access / Salesforce / ブラウザの現行方針

### Outlook

| 操作 | 対応 |
|---|---|
| 受信メールを読む・下書きを作る（こちらから添付を付けるのも可） | する |
| 送信 | **しない**（誤送信を取り消せない） |
| 受信メールの添付を保存・実行する、本文のリンクを開く | **しない**（社内の禁止を自動処理が迂回しないため。`tests/test_outlook.py` が確かめる） |
| New Outlook | **対応しない**（COM が無い） |

使い方は [outlook.md](機能/outlook.md)。

### Teams

ワークフローの Webhook へ投稿するだけ。URL は秘密として扱う。組織内に絞る設定には対応しない（[HISTORY.md](HISTORY.md) 76 章）。
使い方は [teams.md](機能/teams.md)。

### Access

- **既定は `local_copy=True`。** ネットワーク越しに直接開くと遅く、排他に阻まれ、切断で壊れることがある
- **元の DB を更新するときは `local_copy=False` で直接開く。** ローカルコピーを書き戻さない（[HISTORY.md](HISTORY.md) 2 章）
- **控えは `backup=True` のときだけ作る。** 作らないときは、控えのフォルダに触らない
- 大量の出力は、Access 自身に CSV を書かせる `export_csv()` を使う

```mermaid
flowchart TD
    q{"元 DB を更新する？"}
    q -- いいえ --> copy["local_copy=True（既定）<br/>ローカルにコピーして開く"]
    q -- はい --> direct["local_copy=False<br/>元 DB を直接開く"]
    direct --> make{"backup=True ？"}
    make -- いいえ --> none["控えは作らない"]
    make -- はい --> same{"前回の控えと<br/>サイズ・更新日時が同じ？"}
    same -- はい --> none
    same -- いいえ --> backup["日時付きの控えを作る<br/>→ 作り終えてから古い控えを消す"]
```

使い方は [access.md](機能/access.md)。

### Salesforce

- 読み取りが主。書き込みは Salesforce 公式の Data Loader に任せ、使う予定の無い書き込みの機能は足さない
- 認証は External Client App + Authorization Code + Refresh Token Flow。Client Credentials Flow は使わず、ECA 側でも無効にする
- 実行専用のユーザーを使い、権限を最小限にする
- レポートを**何を取るかは管理表（Excel）、いつ何を取ったかは履歴（CSV）**に分ける

```mermaid
sequenceDiagram
    participant C as comken
    participant D as DPAPI
    participant S as Salesforce
    C->>D: client_id・client_secret・refresh_token を読む
    C->>S: refresh_token でアクセストークンを取る
    S-->>C: アクセストークン（Rotation 有効なら新しい refresh_token も）
    C->>D: 新しい refresh_token を書き戻す（Rotation 有効時）
    C->>S: API を呼ぶ
    S-->>C: 401（期限切れ）
    C->>S: アクセストークンを取り直して 1 回だけ再試行
```

使い方は [salesforce.md](機能/salesforce.md)、履歴は [salesforce-downloader.md](機能/salesforce-downloader.md)。

### ブラウザ

- 入口は `SiteBase`。`with` に入ったときに起動し、抜けると閉じる。**`with` は必須**（途中で例外が出たとき Edge が残り、次のドライバー更新まで妨げる）
- **1 サイトに 1 ブラウザ。タブで分けない。** ダウンロード先とログイン状態がブラウザ単位で決まり、タブだと取り違える
- 同じサイトを 2 つ開くときは `name=` で分ける。同じ名前を同時に開くと `BrowserError`
- 書いた順に上から動く（同期）。待ち時間を重ねたいときは `load_many()`
- 設定は config.ini でなく、`BrowserOptions` のクラス変数
- サイト・組織クラスには `OWNER = "プロジェクト名 / 担当者"` が必須。comken の中の公認クラスは `OWNER = "comken"` で免除される

使い方は [browser.md](機能/browser.md)。

## 8. ブラウザ内部設計

ブラウザの機能を保守するときの地図。利用側は `from comken.toolbox.browser import BrowserOptions, Locator, Page, SiteBase` などの公開名だけを使う。

| 変えたいこと | 見るファイル（`toolbox/browser/`） |
|---|---|
| `SiteBase` の起動・所有・終了 | `sitebase.py` |
| 1 サイト分の WebDriver の起動・終了 | `management/sessions.py` |
| Edge の起動失敗・初期化 | `management/startup.py` |
| ポップアップ・複数タブの読み込み | `management/tabs.py` |
| Edge の起動引数 | `options.py` |
| 画面要素の指定方法 | `locator.py` |
| ダウンロード先と完了待ち | `download.py` |
| 公認サイト | `sites/` |
| `Page` 本体・共有の状態・`SitePage` | `page/model.py`・`page/base.py`・`page/site.py` |
| 画面を開く・画面の保存 | `page/navigation.py` |
| クリック・入力・選択 | `page/operations.py` |
| 読み取り・件数・有無 | `page/reading.py` |
| 表示を待つ | `page/waiting.py` |
| ダイアログ | `page/alerts.py` |
| 逃げ道（frame・`find_element`・JavaScript） | `page/escape.py` |

`BrowserSession` に責務を足す前に、上の担当に置けないか確かめる。公開 API を変えたら、browser.md とサンプルも直す。

## 9. 動作環境

| 項目 | 内容 |
|---|---|
| Python | 3.13（CI も 3.13 だけ。3.14 以降は確かめていない） |
| OS | Windows |
| 必須依存 | openpyxl, selenium, pywin32, requests |
| Outlook | 従来版（Classic）が必要 |

## 10. パッケージ構成と配置・運用

### 参照方式: 共有サーバーを直接参照

comken は共有サーバーの 1 か所に置き、各プロジェクトが `PYTHONPATH`（PC に設定済みで配られる）から直接 import する。
コピーも `pip install` もしない。

```mermaid
flowchart LR
    dev["手元で開発"] -->|"リリース"| share["共有サーバーの comken<br/>（リリースした版だけを置く）"]
    share -->|"PYTHONPATH で直接 import"| a["各プロジェクト"]
```

- **切り替えた瞬間に、次に import した全プロジェクトが新しい版になる。** 問題が出たら、前のタグへ戻せば全部戻る
- **代償**: 起動のたびにネットワークを読むので遅く、共有サーバーが落ちると全プロジェクトが止まる
- `comken/` はリポジトリの直下に置く（`src/` にしない）。`PYTHONPATH` がリポジトリのルートを指すため
- `__pycache__` は `%LOCALAPPDATA%\comken-pycache` に作る（`comken/__init__.py`）。`PYTHONPYCACHEPREFIX` があれば、そちらを使う
- 機能のパッケージどうしは独立させる。例外（`excel` → `windows` など）は遅延 import にし、片方が無くても動くようにする

**comken の場所を変えたとき**は、PC に配る `PYTHONPATH` と、各プロジェクトの `.vscode/settings.json`（補完用。`\\` は `//`、`\` は `/` で書く）を直す。

### 配置時に書き換える2ファイル

公開リポジトリなので、社内の値は仮名にしてある。配置するとき、次の 2 か所を実際の値にする。

- `comken/toolbox/salesforce/sites/solution.py` — 組織の My Domain・認証情報の登録名（本番とサンドボックス）
- `comken/services/salesforce_downloader/paths.py` — ダウンロード履歴を置く共有フォルダ

書き換え忘れると必ずエラーになり、仮名のまま間違った結果を出すことはない。版を切り替えても消えないよう、共有サーバーで最初に 1 回だけ実行する。

```bat
git update-index --skip-worktree comken/toolbox/salesforce/sites/solution.py
git update-index --skip-worktree comken/services/salesforce_downloader/paths.py
```

新しい版でこの 2 ファイルが変わっていると、切り替えが止まる。そのときだけ `--no-skip-worktree` で解除し、手で合わせる。

## 11. 開発とリリース

### 開発中（毎日）

1. `python -m pytest -q`・`python -m ruff check .`・`python -m ruff format --check .` を通す
2. 公開 API・例外を変えたら、`python tools\export_for_chat.py` で [ERRORS.md](ERRORS.md) を作り直す

実プロジェクトで開発版を試すときは、そのコマンドプロンプトの中だけで `PYTHONPATH` を手元のクローンに変える。
`setx` は使わない（戻し忘れると、その PC がずっと開発版で動く）。

### リリース時

1. `comken/__init__.py` の `__version__` を変える（**定義はここだけ**）
2. 上のテスト・lint と、ERRORS.md の作り直しをする
3. タグ（`vX.Y.Z`）を付けて公開する
4. **共有サーバーをそのタグへ切り替える**（ここで初めて本番に影響する）

```bat
pushd \\server\share\tools\comken
git fetch --tags
git checkout vX.Y.Z
popd
```

戻すときは、前のタグで同じことをする。

### バージョンの上げ方

| 桁 | 上げる場面 |
|---|---|
| Z（PATCH） | バグ修正だけ |
| Y（MINOR） | 機能の追加。既存のコードはそのまま動く |
| X（MAJOR） | 互換性が壊れる変更 |

### 名前を変えるとき

全プロジェクトが常に最新を参照するので、古い版に固定して逃げることができない。

- **今（使っているのが管理者だけの間）**: 旧名を残さずに変え、利用側のプロジェクトも同じときに直す
- **ほかの人が使い始めたら**: 公開した名前はできるだけ変えない。変えるときは旧名も動くように残し、`__getattr__` で
  `FutureWarning`（「動作しますが、○○に書き換えてください」）を出す。`DeprecationWarning` は既定で表示されないので使わない。
  全プロジェクトを grep して、使われていないと確かめたら旧名を消してよい
