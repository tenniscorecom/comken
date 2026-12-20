# Teams 通知

[README（ドキュメントの入口）へ戻る](../../README.md)

処理の完了や失敗を、Teams のチャンネルへ投稿するための仕組み。
Teams のワークフロー（Power Automate）の Webhook を使う。

---

## 最初に確認すること

| できること | できないこと |
|---|---|
| 決まった 1 つのチャンネルへ、タイトルと本文を投稿する | 個人あてのチャットに送る |
| タイトルの色を変える（失敗は赤など） | ファイルを添付する |
| | Teams のメッセージを読む |

**URL はパスワードと同じに扱う。** ワークフローは「URL を知っている人なら誰でも投稿できる」設定で作るため、
URL が漏れると、そのチャンネルに誰でも書き込めてしまう。コード・config.ini・チャットに貼らず、
[認証情報](credentials.md)に入れる。comken も URL をログやエラー文に出さない。

---

## 準備（チャンネルごとに 1 回）

1. 投稿したいチャンネルの「…」→「ワークフロー」を開く
2. テンプレート「**Webhook 要求を受信したらチャネルに投稿する**」を選び、投稿先のチームとチャンネルを選んで作る
3. 作ったワークフローを編集し、最初の手順「Webhook 要求を受信したとき」の
   **「フローをトリガーできるユーザー」を「すべてのユーザー」にして保存する**
4. 同じ手順に出ている URL をコピーする
5. `python -m comken cred gui` で、サイト名 `teams_daily` のような名前（半角英数字と `_` だけ。日本語は使えない）、
   項目名 `webhook_url` で URL を登録する

手順 3 を「組織内のユーザー」のままにすると、URL だけでは送れない（`TeamsError` の HTTP 401 / 403）。
組織内に絞るには Microsoft Entra ID のトークンが要り、アプリ登録と管理者の承認が必要になるため、comken は対応していない。

---

## 基本の形

```python
from comken.toolbox.credentials import Credentials
from comken.toolbox.teams import CardColor, TeamsNotifier

notifier = TeamsNotifier(Credentials("teams_daily").webhook_url)

notifier.send("売上集計 完了", "3,421 件を処理しました")
```

失敗を知らせるときは、タイトルを赤にする。

```python
try:
    run()
except ComkenError as error:
    notifier.send("売上集計 失敗", str(error), color=CardColor.RED)
    raise
```

| 引数 | 意味 |
|---|---|
| `title` | 太字で大きめに出る 1 行目 |
| `body` | 本文。改行はそのまま改行になる。省略するとタイトルだけ |
| `color` | タイトルの色。`CardColor.RED`（失敗）・`ORANGE`（注意）・`GREEN`（成功）・`BLUE`・`DEFAULT` |

- dry-run（`with dry_run():`）のときは送らず、タイトルだけをログに出す
- 送れなかったときは `TeamsError` になる。メッセージに、直し方（ワークフローの設定・URL・ネットワーク）が出る
- 同じメッセージを送り直すことはしない（2 回届くのを避けるため）。送れなかったら `TeamsError` で止まる

---

## URL が漏れたとき

ワークフローを消して作り直し、新しい URL を登録し直す。消したワークフローの URL には、もう投稿できない。

投稿は、ワークフローを作った人の名前で出る。作った人が異動・退職するとワークフローが止まるので、
チームで使う通知は、残る人のアカウントで作る。
