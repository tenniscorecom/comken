# Excel キー突合転記

`python -m examples.advanced.excel_key_transfer.run` で、CSV をキーで突き合わせて Excel へ転記する例を実行する。
CSV は comken の `CSV` で DataFrame として読み、突合と集計は pandas で行う。

- 1 キー 1 行のマスタは `merge()` でつなぐ（XLOOKUP に相当）
- 1 キーに複数行ある明細は、`groupby().sum()` で 1 行にまとめてからつなぐ（SUMIF に相当）

`merge(..., validate="one_to_one")` を付けると、キーが重複していたときに `MergeError` で止まる。
重複に気づかず行が増える事故を防げる。
