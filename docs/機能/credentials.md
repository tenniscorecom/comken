# 認証情報

[README（ドキュメントの入口）へ戻る](../../README.md)

## credentials

パスワードやトークンを Windows の **DPAPI** で暗号化して保管し、（サイト名, 項目名）で取り出す。

**登録した Windows アカウントの、その PC でしか読めない。** 一番多い事故は、タスクスケジューラの実行ユーザーが登録したときと違うこと。
実際に動かす PC・アカウントで登録する。

```mermaid
flowchart LR
    gui["cred gui<br/>（認証情報の登録.bat）"] --> store
    imp["cred import"] --> store
    store[("%USERPROFILE%\.rpa\system-id.enc")] --> code["Credentials('site_a')"]
    code -->|"cred.save()"| store
```

### 登録（初回だけ）

| 入口 | 向いている場面 |
|---|---|
| `python -m comken cred gui` | 自分の PC で登録する。**平文のファイルを作らない** |
| `python -m comken cred import 認証情報.json` | 同じ値を何台にも配る |

**画面（gui）**: サイト名・項目名・値を入れて「登録する」を押す。登録後に出る文字数で、貼り間違いに気づける。
一覧・削除・JSON の取り込みも同じ画面でできる。値は「値を表示」を押したときだけ読み出し、はじめは伏せ字。
`python -m comken init` で作ったプロジェクトには `認証情報の登録.bat` があり、ダブルクリックで開ける。

**取り込み（import）**: 次の形の JSON を一時的に置いて実行する。

```json
{
  "site_a": {"client_id": "...", "client_secret": "..."},
  "site_b": {"client_id": "...", "client_secret": "..."}
}
```

取り込んだら**平文の JSON は消す**。ただし、**実際に動かす PC・アカウントの `cred list` で読めることを確かめてから**。
別のアカウントで登録していると読み出せず、元の値を失う。`--delete-source` を付けると、取り込みと同時に消える。

```bat
:: 登録済みの一覧
python -m comken cred list
:: 1 件削除
python -m comken cred delete site_a client_id
```

### 使う側

```python
from comken import config
from comken.toolbox.credentials import Credentials

cred = Credentials(config.CREDENTIALS.SITE_A)   # config.ini にはサイト名だけを書く（SITE_A = site_a）
cred.client_id
cred.client_secret

cred.client_secret = new_secret                 # 値を更新する
cred.save()
```

- config.ini のサイト名を `site_a_test` に変えれば、全項目がテスト用に切り替わる
- 1 件だけ取り出すなら `load_credential("site_a", "password")`、保存するなら `save_credential()`
- **2 つのプロセスから同時に書かない。** 排他制御は無い

### パスワードの変更

サイトに変更を求められたとき、**新しいパスワードの入力 → サイトへ送信 → DPAPI へ保存**を続けて行う。
保存するのは、サイトが受け付けた後だけ。片方だけ変わると、次からログインできなくなる。

```python
from comken.toolbox.credentials import Credentials
from comken.toolbox.credentials.prompt import change_password

cred = Credentials(config.CREDENTIALS.AMS)
result = login_page.login(cred.username, cred.password)
if isinstance(result, ChangePasswordPage):
    change_password(cred, result.submit_new_password)
```

- 人がターミナルで 2 回入力する（伏せ字）。サイトに断られたら、理由を見せて聞き直す（既定 3 回。`max_attempts=`）
- 無人で動いていると、300 秒で `TimeoutError` になる（`timeout_seconds=`）
- サイトへの送信が要らなければ `prompt_new_password(cred)`（同じモジュール）
- 変更画面へ飛ばされたことの見分け方は [ブラウザ操作](browser.md#ログイン失敗まわり期限切れ認証エラー非同期の揺れ)
