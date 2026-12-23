# Outlook

[README（ドキュメントの入口）へ戻る](../../README.md)

受信メールを読み、確認用の下書きを作る。**従来版（Classic）の Outlook でしか動かない。**

| できること | できないこと |
|---|---|
| 受信メールを読む（既読・未読は変わらない） | **送信**（下書きまで。送信ボタンは人が押す） |
| 添付があるかを調べる | 受信メールの添付を保存する・リンクを開く |
| 下書きを作る（添付も付けられる） | New Outlook の操作 |

`with` を抜けても、Outlook は閉じない（人が使っているものとして扱う）。

## メールを読む

```python
import logging

from comken.toolbox.outlook import Outlook

logger = logging.getLogger(__name__)

with Outlook() as mail:
    for message in mail.read_messages(subject_contains="売上データ", days=3, folder="日次連携"):
        logger.info("%s / %s", message.received_at, message.subject)
```

新しい順に 1 件ずつ返る。最初の 1 件だけ要るなら、そこで `break` すれば残りは読まない。

| 引数 | 意味 |
|---|---|
| `subject_contains` | 件名に含まれる文字（部分一致だけ）。省略すると絞らない |
| `days` | 何日前までか（既定 7）。大きいほど遅い。`0` は「今から後」になり、ほぼ 0 件 |
| `folder` | 受信トレイ**直下**のフォルダ名。省略すると受信トレイ |

件名と日数は Outlook 側で絞り込むので、受信箱が大きくても全件は読まない。差出人などで絞るときは、受け取ってから Python で判定する。

| `message` の項目 | 内容 |
|---|---|
| `subject` / `body` | 件名 / 本文（HTML メールも文字だけ） |
| `sender` / `sender_address` | 差出人の表示名 / アドレス |
| `received_at` | 受信日時。タイムゾーン付きなので `comken.core.dates.now()` と比べられる |
| `has_attachments` | 添付があるか |

添付の中身が要るときは、送信元に共有サーバーでの受け渡しを頼む。

## 下書きを作る

```python
with Outlook() as mail:
    mail.save_draft(
        to=["taro@example.co.jp", "hanako@example.co.jp"],   # 1 件なら文字列でもよい
        cc="jiro@example.co.jp",
        subject="日次レポート",
        body="添付をご確認ください。",                        # 文字だけ。HTML は使えない
        attachments=[r"C:\作業\report.csv"],
    )
```

- 下書きフォルダに保存される。dry-run ではログだけ
- 添付するファイルが無いと `ComkenFileNotFoundError` で止まる（添付の無い下書きが、そのまま送られるのを防ぐ）

## よくあるつまずき

| 症状 | 直し方 |
|---|---|
| `OutlookError`（起動できない） | 先に Outlook を開く。New Outlook なら従来版に切り替える |
| `OutlookError`（フォルダが無い） | エラーに出る一覧から正しい名前を選ぶ。受信トレイの 2 階層下は指定できない |
| メールが見つからない | `days` を伸ばす → 件名（大文字・小文字も区別する）→ 振り分けルールで別フォルダに入っていないか、の順に見る |
| 遅い | `days` を小さくする |

エラー名から引くときは [エラー対応ガイド](../ERRORS.md#outlook-のエラー)。
