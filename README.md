# otoku-checker
三井住友カードと三菱UFJカードの対象店舗と決済条件を検索します。還元率は利用者が入力する比較用の値です。

## 更新
`python -m pip install -r requirements.txt` の後で `python scraper.py` を実行します。
カード発行会社のHTMLを直接取得し、LLMやAPIキーを使わずに抽出します。公式HTMLの取得や検証に失敗した場合は、直前の `data.json` が維持されます。日付付きの例外は公式の条件文を表示します。

`node verify.cjs` でデータと検索の動作を確認できます。GitHub Actions の Daily Data Update が日本時間03:00に更新を開始し、Search Data Health Check が09:00に公開データを確認します。旧キャッシュと更新補助スクリプトは旧環境との互換性のために残していますが、通常の更新とヘルスチェックは使いません。
