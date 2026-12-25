# examples — 動くサンプル集

comken の使い方を「動くコード」で覚えるためのサンプル。

## 基本の使い方

1つの機能だけを確認したいときは、短い基本サンプルから読む。
どれも外部システムや事前データなしで実行でき、入力データもその場で作る。

| ファイル | 内容 | 実行方法 |
|---|---|---|
| csv_read.py | CSV の検索・抽出・索引・グループ化 | `python -m examples.csv_read` |
| csv_write.py | CSV の新規作成・1行/複数行追記 | `python -m examples.csv_write` |
| excel_read.py | Excel の辞書・タプル・逐次読み取り | `python -m examples.excel_read` |
| excel_write.py | Excel / Sheet で帳票作成・書式設定 | `python -m examples.excel_write` |
| column_mapping.py | コードまたは config.ini の列対応表で Excel へ転記 | `python -m examples.column_mapping` |
| state.py | 前回の実行結果を次回へ持ち越す | `python -m examples.state` |
| logger.py | 単体実行向けのログ設定 | `python -m examples.logger` |
| runtime.py | debug / dry-run の範囲と書き込み抑止 | `python -m examples.runtime` |
| files.py | 日付入りファイルの検索・移動・コピー・zip | `python -m examples.files` |
| utils.py | 差分・再試行・待機・文字列正規化・現在時刻 | `python -m examples.utils` |
| constants.py | 色定数の使い方と、文字列で渡す encoding の例 | `python -m examples.constants` |
| exceptions.py | comken 例外の粒度別の検出 | `python -m examples.exceptions` |

成果物は `examples/output/` に出力される。

## やりたいことから探す（recipes/）

1 つの関数が 1 つのやり方で、すぐ下に実行した結果を書いてある。`python -m examples.recipes` で一覧が出る。

| ファイル | 内容 |
|---|---|
| table_recipes.py | 表の絞り込み・列の加工・集計・突き合わせ |
| csv_excel_recipes.py | CSV と Excel の読み書き・変換・まとめ |
| file_date_recipes.py | ファイルの整理・営業日・前回の続き |
| salesforce_access_recipes.py | Salesforce・Access とほかの表をつなぐ |
| integration_recipes.py | Access・Salesforce・Excel・Outlook・Teams・Box などをつないだ、仕事 1 つ分の流れ |
| pandas_recipes.py | pandas での分析（pandas が入っている PC だけ） |

外部のシステムは見本用の代わり（`sample_data.py` の `Fake` で始まるもの）で動かしている。写すときは、各ファイルの先頭にある本物の書き方に変える。

## 実務シナリオ（advanced/）

複数機能を組み合わせた実務の流れを知りたいときはこちらを読む。
リポジトリのルートから `python -m examples.advanced.<フォルダ名>.run` で実行する。

### 一覧（学ぶ順のおすすめ）

| # | フォルダ | 内容 | 主に使うモジュール | 実行条件 |
|---|---|---|---|---|
| 1 | csv_to_excel_report | CSV を読んで Excel レポートを作る | CSV / Excel / Sheet / Color | なし（同梱データで動く） |
| 2 | excel_key_transfer | CSV を加工して Excel に列マッピング転記 | Table.transfer_from / CSV.group_by / Table.diff | なし（データを自動生成） |
| 3 | table_transfer_design | `Table.transfer_from()` の使い方（`where=` / `result.only_in_read` / `result.only_in_write` / `result.table.replace` / `result.table.filter`） | Table / Table.transfer_from | なし（データを自動生成） |
| 4 | csv_diff_report | 昨日と今日の CSV の差分を色付き Excel レポートに | Table.diff / CSV / set_background | なし（データを自動生成） |
| 5 | csv_date_move | CSV の日付列とファイル名の日付が一致したファイルを移動 | CSV.read / date_in_name / dry_run | config.ini の作成 |
| 6 | daily_batch_template | 日次バッチの流れ（入力を探す → 加工 → Excel 出力） | comken.run / FileFinder / Excel | config.ini + 社内ライブラリ |
| 7 | outlook_inbox | 受信メール → CSV → 結果メールの下書き | Outlook / MailMessage / CSV | Classic Outlook |
| 8 | copy_then_macro | 当日ファイルをコピー → Excel マクロ → 配布 | FileFinder / Excel.run_macro / copy_file | Microsoft Excel + パス設定 |
| 9 | salesforce_query | `query()` / `bulk_query()` の使い分け（大量取得・1件・集計） | SalesforceBase.bulk_query / query | なし（疑似組織で動く） |
| 10 | box_upload | Box にログイン → フォルダへアップロード（上書きは新しいバージョン） | Box / BrowserOptions | Microsoft Edge + Box のアカウント |

### 実行方法

```bash
# 例: CSV → Excel レポート
python -m examples.advanced.csv_to_excel_report.run
```

- 1〜4・9 は外部システム・ネット接続なしでそのまま動く。出力は各フォルダの `output/` に入る
  （9 は Salesforce 組織・認証情報が無くても動くよう、`_fake_org.py` の
  疑似組織が `SalesforceBase._send` だけを差し替えている。
  `bulk_query()` / `query()` 本体のロジックは変えていないので、
  実組織に切り替えるときはそのまま使える）
- 5〜8・10 は各フォルダの Python ファイル冒頭に書いてある事前準備を済ませてから実行する

> **run.py という名前について**: 実プロジェクトのエントリポイントは規約どおり `main.py`（docs/CONVENTIONS.md 参照）。
> examples 内は複数のサンプルが同居し `python -m examples.advanced.<フォルダ名>.run` とモジュール実行するため、
> プロジェクトの main.py と区別して run.py にしている。**サンプルをコピーして実プロジェクトにするときは
> main.py にリネームする**（既存プロジェクトを run.py に合わせる必要はない）。

## 新しいツールを作るときは

VS Code のターミナルで **`python -m comken init プロジェクト名`** を実行する
（`comken/__main__.py` から `comken/tools/new_project.py` を呼ぶ）。
`python -m comken init`（init のみ）で名前を対話入力することもできる。
`comken/templates/新規プロジェクト/` の一式（main.py・config.ini.example・実行.bat・認証情報の登録.bat・docs 3種）が
その名前で作られる。エントリポイントには社内 RPA 基盤の呼び出しが入った状態で出てくる。

`advanced/daily_batch_template` は、その中身に書く**処理の流れ**の参考にする。
「入力ファイルを探す → 加工する → Excel を出力する」という実務でいちばん多い構成に、
エラー処理・ログ・config.ini の書き方が入っている。

ブラウザ自動化のツールなら、`comken/toolbox/browser/sites/cms/pages/` にある
Page Object Model 構成を合わせて使う。書き方は `docs/機能/browser.md` を参照。