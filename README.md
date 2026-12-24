# atcoder

AtCoder のコンテストに出るための環境です。

| コンテスト | 言語 | 採点 | 開催中の生成AI |
|---|---|---|---|
| ABC・ARC・AGC | Python | サンプル | 禁止 |
| 短期 AHC | Python | pahcer | 禁止 |
| 長期 AHC の With AI 部門 | Rust | pahcer と自律ハーネス | 自由 |

使い方の詳しい説明は [docs/guides/index.html](docs/guides/index.html) にあります。

## 準備

```bash
brew install uv rustup
rustup default stable
cargo install pahcer --locked
./scripts/setup
```

## 使い方

```bash
./atc new abc490        # 問題ごとのファイルとサンプルを用意する
./atc test a            # PyPy で確かめる。CPython は --runtime cpython
./atc submit a          # クリップボードに写し、提出ページを開く

./atc new ahc076        # 短期。公式ツールと pahcer の設定までそろう
./atc run -c "貪欲"      # pahcer で採点し、合計点と、本番のケース数に換算した点を出す

./atc new ahc080        # 長期。部門タブで With AI を選んでから始める
cd contests/ahc080 && claude
```

開催中のコンテストの問題を取るには、ログインの Cookie が要ります。
ブラウザの開発者ツールで `REVEL_SESSION` の値を写し、`.env` に書きます。

```
REVEL_SESSION=値
```

Cookie がないときは、公式ツールの zip を `~/Downloads` に置けば短期も長期も始められます。

## 注意

- 開催中に生成AIが禁止されたコンテストでは、Claude Code と Codex を hook が止めます。Codex は、最初に `/hooks` で信頼するまで hook を動かしません
- `.vscode/settings.json` で Copilot を切ってあります。短期 AHC では、補完だけなら規則で認められています
- `templates/ahc-short/` の雛形は生成AIで作りました。開催中に使えるのは、開始前に公開した版だけです。直したら、開始前に commit して push してください。`./atc new` が公開済みかを確かめ、提出コードの先頭に URL を入れます
- このリポジトリは公開です。`contests/` と `.env` は追跡しません。開催中の解答を push しないでください
