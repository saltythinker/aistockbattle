# AI株式投資スタイル対決（日米リアルタイム1ヶ月検証）

Gemini API と GitHub Actions を用いて、7タイプの投資スタイル別AIが日本株30銘柄・米国株30銘柄で1ヶ月間リアルタイム対決する完全自動シミュレーションシステムです。

## 参戦AI（7体）
1. **テクニカルAI**（銘柄名を匿名化した純粋テクニカル分析）
2. **ニュース・イベントAI**（直近ニュース・決算材料重視）
3. **モメンタムAI**（高値圏・出来高急増の順張り）
4. **コントラリアンAI**（RSI・乖離率ベースの売られすぎ逆張り）
5. **センチメントAI**（ニュース言及数・ヘッドライン感情の群衆心理分析）
6. **インデックスAI**（比較基準：日経225 ETF / SPY を初日一括購入して放置）
7. **ランダムAI**（比較基準：完全ランダム売買）

## 主な機能
- **反省メモリ（自動学習）**: 損失確定トレードを分析し、本来の投資スタイルを維持したまま改善ルールを `data/{市場}/lessons.json` に蓄積し次回判断へ自動反映
- **Slack自動通知**: 約定直後に現在ランキング・約定一覧・AI反省ノートをSlackへ自動投稿
- **GitHub Pages ダッシュボード**: ランキング・資産推移グラフ・反省ノート・売買履歴を自動生成

## セットアップ手順
1. このZIPを解凍し、中のファイル一式をGitHubリポジトリへプッシュします。
2. リポジトリの `Settings` → `Secrets and variables` → `Actions` → `New repository secret` で以下2つを登録します。
   - `GEMINI_API_KEY`: Google AI Studio で取得したGemini APIキー
   - `SLACK_WEBHOOK_URL`: Slack Incoming Webhook URL
3. `Settings` → `Pages` で Source を `Deploy from a branch`、Branch を `main`、フォルダを `/docs` に設定します。
4. `Actions` タブ → `AI Stock Battle` → `Run workflow` で `JP` / `decide` を手動実行して動作確認します。

※使用モデルを変更したい場合は `.github/workflows/battle.yml` の `GEMINI_MODEL` を書き換えてください。
