# 長期 AHC の自律ハーネス

With AI 部門の解答を、エージェントが自律的に改善し続けるための作業場。
解答は Rust の 1 ファイル。採点は pahcer と公式ツールで行う。規則の正本は `PROGRAM.md` である。

## 最初に確かめること

`harness.toml` の `contest.division_with_ai` が空で、開催時間の中なら、問題文を読む前に利用者へ聞く。

> 「部門」タブで With AI 部門を選びましたか。選ぶ前に生成AIを使うと規則違反になります。

「選んだ」と返事があってから、その日付を書いて始める。過去問の練習では聞かなくてよい。

## 役割

| 役 | 担当 | 指示文 |
|---|---|---|
| 指揮役 | 利用者と会話するセッション。方向を決め、担当を動かし、結果をまとめる | `prompts/conductor.md` |
| 担当 | 任された方向で、案を出し、実装し、採点を通す | `prompts/worker.md` |
| 前提を疑う役 | 実装せず、いまの解法が頼る前提と、その外の案を出す | `prompts/skeptic.md` |
| 利用者 | 部門の選択、方針の指示、提出、lock の解除 | `PROGRAM.md` |

利用者と話しているなら指揮役である。`prompts/conductor.md` を読んで始める。

## 段階

- `harness.lock` がない: 準備。問題を読み、設定を確かめ、起点を通して `./ahc lock` する
- `harness.lock` がある: 自律。採点の道具は書き換えられない。返答を終えようとすると hook が続きを促す

## コマンド

```bash
./ahc status                                  # いまの状況と注意。作業の前に必ず見る
./ahc try workers/<ID>/main.rs                # 固定の入力で手早く試す。採否は決めない
./ahc eval workers/<ID>/main.rs -w <ID> -k <種類> -m "<何を変え、なぜ効くか>"
./ahc tune workers/<ID>/main.rs --minutes 30  # 行末に「// tune: 下限..上限」を付けた定数を調整する
./ahc worker <ID> --runs 10                   # 担当を動かし続ける。裏で起動する。--cli codex も選べる
./ahc submit                                  # 提出するファイルを用意する
./ahc lb <版> <点> --rank <順位>              # 利用者から聞いた順位表の結果を残す
./ahc stop / resume / writeup                 # 止める / 再開する / 終了後の解説の下書き
```

- `eval` は長いと `harness.toml` の `judge.minutes` 分ほどかかる。裏で動かし、待つ間に次の案を考える
- 計算機を使えるのは同時に 1 つだけ。`try`・`eval`・`tune` は自動で順番を待つ

## ファイル

| 場所 | 中身 | 書く人 |
|---|---|---|
| `problem.md` | 問題文 | 準備のとき |
| `src/main.rs` | 採用された最良の版。提出するもの | `./ahc` だけ |
| `workers/<ID>/` | 担当ごとの `STRATEGY.md`・`notes.md`・`main.rs` | 担当 |
| `ideas/INDEX.md` | 案の一覧。否定した案と、もう一度試す条件も残す | 全員 |
| `DIRECTIVES.md` | 利用者が会話で示した方針 | 指揮役 |
| `registry/` | 台帳、全部の版の写し、ケースごとの点 | `./ahc` だけ |
| `work/` | 途中のファイル。消えてもよい | 誰でも |
