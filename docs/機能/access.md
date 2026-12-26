# Access

[README（ドキュメントの入口）へ戻る](../../README.md)

Access のクエリやマクロを動かし、結果を CSV や `Table` で受け取る。Access が入った Windows PC で動く。

```python
from comken.toolbox.access import AccessDatabase

with AccessDatabase(r"C:\作業\顧客.accdb") as db:
    db.run_macro("M_日次")                                # マクロ
    db.run_query("QA_日次更新")                           # 保存済みの更新・追加・削除クエリ
    db.export_csv("T_出力", r"C:\作業\顧客.csv")          # Access 自身に CSV を書かせる
    table = db.read_table("Q_売上_期間")                  # Table で受け取る
```

| やりたいこと | 使うもの |
|---|---|
| 大量の件数を CSV にする | `export_csv()`（Python のメモリに載せない。文字コードは `cp932`（既定）か `utf-8-sig`） |
| 1 行ずつ処理する | `iter_rows()`（`list` にすると全件がメモリに載る） |
| VBA の関数を呼ぶ | `run_function("集計処理", "東日本")` |
| 使える名前を調べる | `table_names()` |

## 元の DB を更新するとき

**既定では元の DB を直接開くので、変更はそのまま元の DB に残る。**

```python
with AccessDatabase(r"\\server\share\顧客.accdb", backup=True) as db:
    db.run_macro("M_日次")
```

読むだけで、ネットワーク越しの遅さや排他を避けたいときは `local_copy=True` を付ける。一時フォルダにコピーして開き、閉じたら消す。
コピーへの変更は元の DB に残らない。

- **控えは `backup=True` のときだけ作る。** 作らずに途中で落ちると、元の DB が壊れたままになることがある
- 残るのは最新の 1 個。世代を残すなら `backup_days=7`、置き場所を変えるなら `backup_dir=`
- 控えは自動では戻さない。中身を確かめて、人がコピーする
- `dry_run()` 中は、マクロ・VBA・CSV の出力をしない

---

## SQL は Access の保存済みクエリに置く

**Python には SQL を書かず、クエリの名前と値だけを渡す。** クエリデザイナーで見て直せ、条件の置き場所が 1 つに決まる。

### テーブル・クエリ・マクロの名前

先頭を「大文字の種別 + `_`」にし、内容を続ける。

| 種別 | 先頭 | 例 | 使うメソッド |
|---|---|---|---|
| テーブル | `T_` | `T_売上` | `read_table` / `export_csv` / `iter_rows` |
| マスタのテーブル | `TM_` | `TM_顧客` | 同上 |
| 選択クエリ | `Q_` | `Q_売上_期間` | 同上 |
| パススルークエリ（社内 DB の書き方の SQL） | `QP_` | `QP_Oracle_売上` | 同上 |
| アクションクエリ（**データが変わる**） | `QA_` | `QA_売上_日次追加` | `run_query` |
| マクロ | `M_` | `M_日次` | `run_macro` |

- **マスタは、キーから値を引くために人が保守する表**（会社名 → ID など）。処理のたびに中身が増える・入れ替わる表は `T_` にする
- マスタに `M_` は使わない（マクロの印）
- 番号は付けない。実行順はマクロに書く
- `クエリ1` のままにしない。空白・記号は避ける（`~` で始まる名前は Access の内部用）
- 値を渡すクエリは、使う TempVars の名前をクエリの説明に書く

### クエリを動かす順番はマクロに書く

**続けて動かすクエリは `M_` マクロにまとめ、Python は `run_macro("M_...")` を呼ぶだけにする。**
自動処理が止まっても、人が Access を開いて同じマクロを実行すれば、同じ結果になる。

```mermaid
flowchart LR
    rpa["Python"] -->|"run_macro('M_日次')"| macro["マクロ M_日次<br/>（実行順と、値の既定を持つ）"]
    person["人（自動処理が止まったとき）"] -->|"Access で実行"| macro
    macro --> qa1["QA_売上取り込み"] --> qa2["QA_重複削除"] --> qa3["QA_集計"]
```

```text
M_日次 の中身:
  SetWarnings いいえ
  開始日 が未設定なら → TempVars!開始日 = Date() - 1
  QA_売上取り込み → QA_重複削除 → QA_集計 を実行
```

- **1 行目で `SetWarnings` を「いいえ」にする。** 切らないと、確認のダイアログで止まる
- **値の既定はマクロに置く。** Python からしか渡さないと、手で動かしたときに値が空になる
- **`OnError` で「次へ」にしない。** Python が失敗に気づけなくなる
- 説明欄に「何をするか・手で動かしてよいか」と、変更した日付・内容を書く（`.accdb` は差分を比べられない）
- Python からは、マクロ全体の時間しか見えない。工程ごとの記録が要るときは、その工程を Python に出す

読み取り、更新クエリ 1 本だけの実行、分岐やループの要る処理は、Python から直接呼んでよい。

---

## 値を渡す（TempVars）

**マクロの既定を上書きしたいときだけ渡す**（過去分のやり直しなど）。

```python
from datetime import date

with AccessDatabase(r"C:\作業\顧客.accdb") as db:
    db.set_temp_vars({"開始日": date(2026, 10, 1), "終了日": date(2026, 10, 31)})
    table = db.read_table("Q_売上_期間")
```

クエリの側では `[TempVars]![名前]` で受け取る。

```sql
WHERE 日付 >= [TempVars]![開始日] AND 日付 <= [TempVars]![終了日]
```

- 渡せるのは `str` / `int` / `float` / `bool` / `date` / `datetime`。`date` はその日の 0 時になる。`None` とリストは渡せない
- 閉じると消える。途中で消すときは `clear_temp_vars()`。`dry_run()` 中も設定する（外部に影響しないため）
- 値はログにもエラーにも出さない（顧客情報のことがあるため）
- **パススルークエリ（`QP_`）の中では使えない。** SQL がそのまま社内 DB へ送られるため。渡し方は
  [Python 規約 14 章「Oracle」](../CONVENTIONS_PYTHON.md#oracle-access-のパススルークエリで読む)

### 実機で未確認の点

**保存済みクエリが、`read_table` や `export_csv` の中で `TempVars` を読めるかは、Access が入った PC で確かめていない。** 最初に使う前に確かめる。

1. `T_確認` と、`[TempVars]![値]` を条件に使う `Q_確認` を作る
2. `db.set_temp_vars({"値": 1})` のあと、`db.read_table("Q_確認")` と `db.export_csv("Q_確認", パス)` を実行する
3. 期待した行だけが返るかを見る

うまくいかないときは、値をマクロや VBA に渡す形に変え、comken の担当者へ知らせる。
