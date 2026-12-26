# comken.toolbox.salesforce

[README（ドキュメントの入口）へ戻る](../../README.md)

Salesforce のレコードとレポートを API で読み書きする。引数・戻り値・例外の詳しい説明は docstring にある。

> [!note] 組織名の書き方
> このリポジトリは公開しているため、**実際の組織名・サイト名は書かない**。`Solution` は仮の名前で、
> 組織名・URL・レポート ID は配置するときに書き換える。

## 使い方

```python
from comken.toolbox.salesforce.sites import Solution

with Solution() as sf:
    accounts = sf.query("SELECT Id, Name FROM Account")    # 行数の上限なし・ページ送り自動
    new_id = sf.insert("Account", {"Name": "新規取引先"})
    sf.update("Account", record_id=new_id, data={"Name": "更新後"})
    new_ids = sf.insert_many("Account", [{"Name": "A"}, {"Name": "B"}])  # 200 件ずつまとめて送る
    new_ids = sf.insert_many("Account", table)              # Table も渡せる（列名は API 参照名にしておく）

    rows = sf.report.get("00O000000000001")                # レポートは上限 2000 行

    sf.metrics.log_summary()                               # API の使用量を最後にまとめて出す

with Solution(sandbox=True) as sf:           # 同じ組織のサンドボックス
    ...
with Solution(prefix="solution_test") as sf:  # 別の名前で登録した認証情報を使う
    ...
```

- SOQL の書き方は [Python 規約 14 章](../CONVENTIONS_PYTHON.md#14-accessoraclesalesforce-のクエリ)
- 書き込み（`insert` / `insert_many` / `update` / `upsert` / `delete`）は `dry_run` 中は行わない
- `with debug():` の中では、送った SOQL と値（dry-run で送らなかった値も）が DEBUG のログに出る。顧客情報が `logs/` に残るので、確かめ終わったら消す
- 秘密の値は DPAPI から読むので、コードにも config.ini にも書かない

### どのメソッドで読むか

| 場面 | 使うもの | 注意 |
|---|---|---|
| 少量・集計（`GROUP BY` など） | `query()` | 大量だと往復が増えて遅い |
| メモリに載せず1行ずつ | `query_rows()` | |
| 件数が多い・定期的に同じ SOQL を回す | `bulk_query()` | 下の「Bulk API の制約」 |
| 既にあるレポートをそのまま | `sf.report.get()` | 上限 2000 行 |
| 項目名・型・参照先を調べる | `describe_object("Account")` | 結果を保存しない（呼ぶたびに通信する） |

**Bulk API の制約**（動くサンプルは `examples/advanced/salesforce_query/`）

- 集計関数・`GROUP BY`・`OFFSET`・副問い合わせは使えず、400 で止まる。`query()` へ黙って切り替えることはしない
- 値はすべて文字列で返る（`"0012"` の先頭の 0 が消えないように）
- 列は CSV の見出しから取るので、0 件でも列名が残る

**副問い合わせは「子 1 件 = 1 行」に展開する**（`query()` / `query_rows()`）

```python
with Solution() as sf:
    rows = sf.query("SELECT Name, (SELECT LastName, Email FROM Contacts) FROM Account")
```

- 列名は `Contacts.LastName` の形。親の項目は子の行ごとに繰り返す
- 子が 0 件の親も 1 行残る（子の列は空文字）
- 副問い合わせは 1 つだけ。2 つ以上は行が組み合わせで増えるので、通信する前に `SalesforceError` で止まる

### `insert_many()` が失敗したとき

| 起きたこと | 例外 | 見るもの |
|---|---|---|
| 一部の行が断られた（残りは作り終えている） | `SalesforceInsertError` | `record_ids`（入力と同じ順。失敗した行は `""`）と `failures`（0 始まりの位置と理由） |
| ある回が丸ごと失敗して止まった | `SalesforceInsertStoppedError` | 上の 2 つ（止まる前の回まで）、止まった回 `records[stopped_at:batch_end]`、`maybe_created` |

**作れた行は取り消されない。** 失敗した行だけを作り直す。`maybe_created` が `True`（5xx・通信切れ・結果の数が合わない）の回は、
**作れていることがある**ので、そのまま送り直すと二重になる。`False`（4xx・認証の取り直しを断られた）は作られていない。

---

## つないで確かめる（コマンド）

### 1. 管理者に依頼する

1. RPA 専用の実行ユーザーを作る（「API の有効化」権限）
2. External Client App（ECA）を作り、**Authorization Code + Refresh Token Flow を有効**にする。スコープは `api refresh_token`
3. **Client Credentials Flow は無効**にする（secret だけでつなげる入口が残るため）
4. Refresh Token Rotation を有効にする（推奨）
5. Callback URL に `https://localhost:8080/auth/callback` を入れる
6. Consumer Key / Consumer Secret を受け取る

### 2. 登録してつなぐ

```bat
:: 登録（開いた画面で solution / api_client_id・api_client_secret を入れる。平文のファイルは作らない）
python -m comken cred gui

:: 初回認可（表示された URL をブラウザで開いて承認し、リダイレクト先の URL を貼り付ける）
python -m comken sf setup

:: つないでみる（読むだけ。--rows N で中身も出す）
python -m comken sf report --report-id 00O...
```

**実際に動かす PC・Windows アカウントで登録する。** DPAPI は登録した本人とその PC でしか復号できない
（一番多い事故。保管の仕組みは [credentials](credentials.md#credentials)）。

組織は `--site`（番号か組織名）か `--domain`（URL）、別の名前の登録は `--prefix` で選ぶ。

| 画面・場所 | 同じ値の名前 |
|---|---|
| Salesforce の画面（ECA） | Consumer Key / Consumer Secret |
| DPAPI のキー名 | `api_client_id` / `api_client_secret` |
| comken のコード | `client_id` / `client_secret` |

### secret を入れ替える

| コマンド | すること | 影響 |
|---|---|---|
| `sf rotate --app-id ... --stage-only` | 新しい secret を発行するところまで | **発行される**が切り替わらない |
| `sf rotate --app-id ...` | DPAPI へ保存して切り替える | **旧 secret は猶予のあと無効になる** |

API から secret を入れ替えられるかと応答の項目名は、公開資料で確認できていない。先に `--stage-only` で確かめる。

### 失効させたいとき

ECA の画面で「Revoke」し、`python -m comken sf setup` からやり直す。
Refresh Token Rotation で新しくなった token は、comken が自動で DPAPI へ書き戻す。

### トラブルシュート（認証まわり）

| 症状 | 確認 |
|---|---|
| `INVALID_CLIENT_ID` / `INVALID_CLIENT_SECRET` | `python -m comken cred list` の値が ECA の Consumer Key / Secret と一致するか |
| `INVALID_AUTH_CODE` | 承認してから 10 分以上たった。`sf setup` からやり直す |
| `invalid_grant` / `invalid_request` | 別の回の `sf setup` の URL を貼った。1 回の実行の中で終わらせる |
| `UNSUPPORTED_GRANT_TYPE` | ECA で Authorization Code + Refresh Token Flow が有効か |
| `INVALID_REFRESH_TOKEN` | 失効済み。`sf setup` からやり直す |
| 401 が返る（`refresh_token` は新しい） | ECA の「Manage Refresh Tokens」で過去の token の状態を見る |
| 連携アプリが見つからない | ECA の組織と `DOMAIN_URL` が合っているか（`login.salesforce.com` では動かない） |

---

## 認証フロー

**既定は Authorization Code + Refresh Token Flow。** ユーザー名・パスワードは使わない。
Client Credentials Flow は `client_secret` だけでつなげてしまうため本番では使わない。
選んだ理由と、JWT へ移る条件は [設計判断の履歴](../HISTORY.md#認証方式-external-client-app-authorization-code-refresh-token-flow)。

- **アクセストークンの残り時間は計算しない。** 期限は組織の設定で変わるため、401 が返ったら取り直して同じ要求を送り直す
- 認証方式を差し替えるとき・テストのときだけ `auth=` を渡す。`RefreshTokenOAuth` を自分で作る場合は
  `on_refresh_token` に保存する関数を渡す。**省略すると新しい token が保存されず、次の起動で古い token を使う**

---

## クラス設計

`SalesforceBase` が HTTP の土台で、認証（`auth`）・計測（`metrics`）・レポート（`report`）を部品として持つ。
組織ごとのクラスはこれを継承する。

| 判断 | 理由 |
|---|---|
| レポートは継承せず持たせる | 継承にすると、`Solution` からレポートと `query()` の両方を呼べない |
| 認証は継承せず持たせる | 認証は「トークンを取る部品」。JWT への差し替えが入れ替えだけで済む |
| URL は config.ini でなくクラスに書く | 組織に固定された値で、環境では変わらない。組織と URL の取り違えも防げる |

### 組織を増やす

`comken/toolbox/salesforce/sites/` に、`SalesforceBase` を継承したファイルを 1 つ足す（1 組織 = 1 クラス）。自動で登録される。

| 書くもの | 内容 |
|---|---|
| `DOMAIN_URL` | My Domain の URL。**空だと登録されない** |
| `CREDENTIAL_PREFIX` | DPAPI に登録した名前 |
| `SANDBOX_DOMAIN_URL` / `SANDBOX_CREDENTIAL_PREFIX` | サンドボックスの URL と登録名（別のクラスは作らない） |
| `OWNER` | 「プロジェクト名 / 担当者」。空だと起動時に止まる |

クラスに足すのは、その組織でしか通じないもの（よく使うレポートの ID など）だけにする。`_` で始まるファイルは登録されない。
プロジェクト側に置くかライブラリに入れるかは
[規約「サイト／組織クラスを昇格させる基準」](../CONVENTIONS.md#10-サイト組織クラスを昇格させる基準)。

### URL から組織を選ぶ

```python
from comken.toolbox.salesforce.report import report_id_from_url
from comken.toolbox.salesforce.sites import site_for

report_url = "https://example.my.salesforce.com/lightning/r/Report/00O000000000001/view"

with site_for(report_url)() as sf:
    rows = sf.report.get(report_id_from_url(report_url))
```

- 登録していない組織や、ID の無い URL は例外になる。`○○.lightning.force.com` の URL も同じ組織として読む
- `site_for(url, sandbox=True)` は、本番の URL からその組織のサンドボックスを返す。
  **同じ ID のレポートがサンドボックスにもあることが前提**で、データが違うので件数は参考値になる

---

## レポート — 2000行の壁

**同期・非同期のどちらも 2000 行が上限**
（[公式の制限](https://developer.salesforce.com/docs/atlas.en-us.api_analytics.meta/api_analytics/sforce_analytics_rest_api_limits_limitations.htm)）。
非同期の利点は、重いレポートでタイムアウトしにくいことと、実行できる回数が多いこと（同期 500 回/時、非同期 1200 回/時）だけ。

| 段 | やること | 使うとき |
|---|---|---|
| 1. 止める | 切り捨てられたら `SalesforceReportTruncatedError` で止まる（既定） | 常に |
| 2. 分ける | 日付などのフィルタで区切って複数回取り、つなげる | 1 区間が 2000 行に収まる |
| 3. SOQL にする | `query()` に書き換える | 1 区間でも超える |
| 4. 画面からエクスポートする | 下の「4段目」 | 統合レポートなど、ほかで取れない |

**1 段目を警告にしない。** 今日は 1998 件で通り、明日 2001 件で黙って 3 件欠けるのが一番危ない。
承知のうえで切り捨てるときだけ `allow_truncated=True` を渡す。
3 段目を先回りで全部やる必要はない。切り捨ては計測に残るので、出てきたものから直す。

### レポート形式

TABULAR（表）・SUMMARY（サマリー）・MATRIX（マトリックス）を読み、**明細の行だけ**を 1 枚の `Table` で返す。

- 行と列のグループは、段の数だけ列になる（値は画面の表示名）。小計と合計は含めない
- 0 件でも列名は残る
- 明細の列が無い集計だけのレポートと、統合レポート（MULTI_BLOCK）は例外で止まる

### 4段目（最終手段）: 画面のエクスポート機能を直接叩く

`comken.toolbox.browser.sites.salesforce` を使う。重い手段なので、先に 3 段目で足りるかを確かめる。
接続アプリの登録が要らないので、一時的に使いたいときにも向く。

```python
from comken.toolbox.browser.sites.salesforce import site_for

with site_for(report_url)() as sf:
    sf.login_with_credentials()  # ID・パスワードは DPAPI から。MFA の承認は人が行う
    reports = {report_url: "出力先/売上.csv"}   # URL → 保存先
    for report_id, path in sf.export_reports(reports):
        ...
```

- **ログインだけブラウザで行い、ダウンロードは requests で並列に行う。** requests だけでログインしようとすると、
  ログイン画面へ戻される組織がある（実機で確認済み）
- ログインを次回も使うには `OPTIONS.PROFILE_ROOT` を設定する（[ログイン状態を残す](browser.md#ログイン状態を残す)）
- 件数が多く、途中でセッションが切れるときは `keep_alive_report_id` に軽いレポートの ID を渡す（暫定の対処）
- CSV の末尾に付く著作権表示などは、保存する前に取り除く。文字コードの既定は `cp932`
- クラス名は API 側と同じ `Solution`。URL と登録名は API 側のクラスから読むので、二重に書かない

### 「Analytics API」という名前

`sf.report` が使うのは Reports and Dashboards REST API で、Salesforce は「Analytics API」とも呼ぶ。
検索で先に出てくる **CRM Analytics（旧 Tableau CRM）は別ライセンスの製品で、関係ない。**

---

## 計測

`sf.metrics` が、呼び出し回数（組織別・呼び出し元別）・送り直した回数・所要時間・レポートの切り捨てを数え、ログと CSV に残す。
レスポンスの `Sforce-Limit-Info` から、組織全体の 24 時間の API 使用量も記録する。
**切り捨てが出たレポートが、SOQL に書き換える候補になる。**
