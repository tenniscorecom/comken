# 日付・営業日・年度

[README（ドキュメントの入口）へ戻る](../../README.md)

`comken.core.dates` で、営業日の判定と日付の計算をする。ネットワークには出ない。

```python
from comken.core.dates import is_workday, today, workday

if is_workday(today()):
    ...

next_day = workday(today(), 1)     # 次の営業日
```

## 営業日

**土日・国民の祝日・会社休日を休みとして数える。** `skip_weekends=False` を付けると、土日も祝日でなければ営業日になる。

| 欲しいもの | 書き方 |
|---|---|
| 営業日か / 祝日か / 祝日の名前 | `is_workday(d)` / `is_holiday(d)` / `holiday_name(d)` |
| n 営業日後・前（Excel の `WORKDAY`） | `workday(d, 3)` / `workday(d, -1)` |
| その日が休みなら、次・前の営業日 | `workday_on_or_after(d)` / `workday_on_or_before(d)` |
| 月の最初・最後・第 n 営業日 | `first_workday(d)` / `last_workday(d)` / `nth_workday(d, 3)` |
| 営業日の数（両端を含む。Excel の `NETWORKDAYS`） | `count_workdays(start, end)` |
| 続く休みの日のリスト | `non_workdays_after(d)` / `non_workdays_before(d)` |

`nth_workday` は、その月に第 n 営業日が無いと `WorkdayNotFoundError` になる。

**`workday` と `workday_on_or_*` の違い**は、`d` が営業日のときに出る。2026 年の連休（5/2〜5/6 が休み）の例。

| 関数 | `d` = 5/1（営業日） | `d` = 5/2（休み） |
|---|---|---|
| `workday(d, 1)` | 5/7 | 5/7 |
| `workday(d, -1)` | 4/30 | 5/1 |
| `workday_on_or_after(d)` | **5/1** | 5/7 |
| `workday_on_or_before(d)` | **5/1** | 5/1 |

## 日付の計算

```python
from datetime import date

from comken.core.dates import date_in_name, fiscal_year, month_end, month_start, now, parse_cell_date

now()                                # タイムゾーン付きの現在時刻
month_start(date(2026, 8, 20))       # → 2026-08-01
month_end(date(2024, 2, 15))         # → 2024-02-29
fiscal_year(date(2026, 3, 31))       # → 2025（4 月始まり）

parse_cell_date("2026/04/22")        # → 2026-04-22（Excel や CSV のセルの値を date にする）
parse_cell_date("日付ではない")      # → None（例外にしない）
date_in_name("売上_20260729.csv")    # → 2026-07-29（ファイル名の最初の日付）
```

- 今の時刻と今日は、`datetime.now()` でなく `now()` / `today()` から取る（[規約 4 章](../CONVENTIONS.md#4-日時)）
- 書式の変換は標準の `strftime` / `strptime` を使う（`today().strftime("%Y%m%d")`）

---

## 会社用カレンダー

```mermaid
flowchart LR
    A["内閣府の syukujitsu.csv"] --> B["python -m comken holidays"]
    C["build.py 冒頭の定数<br/>（会社休日）"] --> B
    B --> D["company_calendar.csv"]
    D --> E["Python"]
    D --> F["VBA"]
```

ファイルは `comken/core/dates/`（CSV はその下の `data/`）にある。Python も VBA も、できた `company_calendar.csv` だけを読む。
国民の祝日と会社休日が重なった日は、国民の祝日の名前になる。土日と重なっても振り替えない。

### 年 1 回の更新手順

内閣府は毎年 2 月ごろ、翌年分の祝日を公表する。

1. <https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv> をダウンロードする
2. `comken/core/dates/data/syukujitsu.csv` に上書きする（文字コードも中身も変えない）
3. `python -m comken holidays` を実行する
4. comken をリリースする（[手順](../ARCHITECTURE.md#リリース時)）。共有サーバーを切り替えると、全プロジェクトに効く

### 会社休日の変え方

`comken/core/dates/build.py` の冒頭を直し、上の手順 3・4 を行う。

```python
COMPANY_HOLIDAYS = {        # 毎年繰り返す休み（月, 日）
    "年末年始休暇": ((12, 29), (12, 30), (12, 31), (1, 1), (1, 2), (1, 3)),
}
COMPANY_HOLIDAYS_EXTRA = ()  # その年だけの休み。date(2026, 12, 28) のように足す
```

### 収録期間を過ぎたら

**`company_calendar.csv` の最後の年より先は、祝日も会社休日も付かず、土日だけで判定する。** 誤って休みとしてレポートを取り逃すより、
動かしてログで気づくほうが被害が小さいため。次のときに WARNING が出る。

| いつ | 回数 |
|---|---|
| 今日が最終日の 30 日前を切った | 1 日に 1 回 |
| 最終日より先の日付を聞いた | 1 回の実行につき 1 回 |

### VBA から読む

UTF-8（BOM 付き）なので `ADODB.Stream` で読む。**`Open` 文だと祝日名が化け、1 行目に BOM が混ざる。**
共有サーバーの comken にある CSV を、そのまま参照する。

```vba
' 祝日・会社休日の Dictionary を返す（キーは "2026-01-01" の形、値は名前）
Function LoadCalendar(ByVal csvPath As String) As Object
    Dim dict As Object, stm As Object, lines() As String, i As Long, parts() As String
    Set dict = CreateObject("Scripting.Dictionary")
    Set stm = CreateObject("ADODB.Stream")
    stm.Type = 2                 ' adTypeText
    stm.Charset = "UTF-8"
    stm.Open
    stm.LoadFromFile csvPath
    lines = Split(stm.ReadText, vbCrLf)
    stm.Close
    For i = 1 To UBound(lines)   ' 0 行目は見出し（date,name）
        If Len(lines(i)) > 0 Then
            parts = Split(lines(i), ",")
            dict(parts(0)) = parts(1)
        End If
    Next i
    Set LoadCalendar = dict
End Function

' 使い方: If cal.Exists(Format(d, "yyyy-mm-dd")) Then ...
```
