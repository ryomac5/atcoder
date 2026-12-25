"""./atc の入口。

./atc new abc490              ABC・ARC・AGC を用意する
./atc new ahc076              短期 AHC を用意する（Python）
./atc new ahc080              長期 AHC を用意する（Rust と自律ハーネス）
./atc test a                  サンプルで確かめる
./atc run -c "貪欲"            AHC: pahcer で採点し、合計点も出す。後ろの指定は pahcer にそのまま渡る
./atc submit a                解答をクリップボードに写し、提出ページを開く
"""

import argparse
import json
import sys
from pathlib import Path

from atc import ahc, algo
from atc.contest import AHC_LONG, AHC_SHORT, ALGO, Contest, build_contest, check_name, find_contest, save_contest
from atc.env import ROOT, RUNTIMES, TEMPLATES, AtcError
from atc.site import fetch_contest

DEFAULT_CASES = 100


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atc", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    new = commands.add_parser("new", help="コンテストのフォルダを作る")
    new.add_argument("contest", help="例: abc490, ahc076")
    new.add_argument(
        "zip", nargs="?", help="AHC の公式ツールの zip。パスか URL。省くと問題ページか ~/Downloads から探す"
    )
    direction = new.add_mutually_exclusive_group()
    direction.add_argument("--max", dest="objective", action="store_const", const="max", help="AHC: 大きいほど良い問題")
    direction.add_argument("--min", dest="objective", action="store_const", const="min", help="AHC: 小さいほど良い問題")
    new.add_argument("--cases", type=int, default=DEFAULT_CASES, help="AHC: 手元の入力の数")
    new.add_argument("--runtime", choices=RUNTIMES, default="pypy", help="短期 AHC: 解答を動かす Python")
    new.add_argument(
        "--template", choices=["main", "sa", "sa_max", "beam"], default="main", help="短期 AHC: 解答の雛形"
    )
    length = new.add_mutually_exclusive_group()
    length.add_argument("--short", dest="is_long", action="store_false", default=None, help="AHC: 短期として作る")
    length.add_argument("--long", dest="is_long", action="store_true", default=None, help="AHC: 長期として作る")

    test = commands.add_parser("test", help="サンプルで確かめる")
    test.add_argument("letter", type=str.lower, help="問題の記号。例: a")
    test.add_argument("-c", "--contest", help="省くと、いまいるコンテストか、最後に作ったコンテスト")
    test.add_argument("--runtime", choices=RUNTIMES, default="pypy", help="解答を動かす Python")

    commands.add_parser("run", help="AHC: pahcer で採点し、合計点も出す", add_help=False)

    submit = commands.add_parser("submit", help="解答を写して提出ページを開く")
    submit.add_argument("letter", type=str.lower, nargs="?", default="a", help="問題の記号。AHC では省く")
    submit.add_argument("-c", "--contest", help="省くと、いまいるコンテストか、最後に作ったコンテスト")
    return parser


def create_contest(args: argparse.Namespace) -> None:
    name = check_name(args.contest)
    contest = build_contest(name, fetch_contest(name), args.is_long)
    # 用意の途中で失敗しても、AI を止める仕組みは先に効かせる
    save_contest(contest)
    if contest.ai == "forbidden":
        place_guard(contest)
    waiting = contest.describe_wait()
    if waiting and contest.kind != ALGO:
        print(f"{contest.title}: {waiting}")
        if contest.kind == AHC_SHORT:
            print(f"- {ahc.describe_templates(contest)}")
        return
    if contest.kind == ALGO:
        notes = algo.set_up_contest(contest)
    else:
        notes = ahc.set_up_contest(contest, args.zip, args.objective, args.cases, args.runtime, args.template)
    print(f"contests/{contest.name} を用意した: {contest.title}")
    for note in notes:
        print(f"- {note}")
    print(describe_next(contest))


def describe_next(contest: Contest) -> str:
    folder = f"contests/{contest.name}"
    if contest.kind == ALGO:
        return f"解答は {folder}/a.py。確かめるには ./atc test a"
    if contest.kind == AHC_LONG:
        return f"部門タブで With AI を選んでから、cd {folder} && claude で始める"
    return f"解答は {folder}/main.py。採点は ./atc run"


def place_guard(contest: Contest) -> None:
    """生成AIが禁止のコンテストに、エージェント向けの注意と、開催中だけ効く hook を置く。"""
    text = (TEMPLATES / "no-ai" / "AGENTS.md").read_text(encoding="utf-8")
    for key, value in [("NAME", contest.name), ("START", contest.start), ("END", contest.end)]:
        text = text.replace("{{" + key + "}}", value)
    (contest.directory / "AGENTS.md").write_text(text, encoding="utf-8")
    (contest.directory / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")

    # Claude Code は起動したフォルダの設定だけを読むので、コンテストごとに要る。hook 自身が壊れたときも通さない。
    # Codex はルートの .codex/hooks.json も読むので、ここには置かない
    command = f'python3 "{ROOT / "src" / "atc" / "hooks" / "ai_guard.py"}"'
    entry = {"hooks": [{"type": "command", "command": command, "onFailure": "block"}]}
    settings = {"hooks": {"UserPromptSubmit": [entry], "PreToolUse": [entry]}}
    path = contest.directory / ".claude" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args, rest = parser.parse_known_args(argv)
    if rest and args.command != "run":
        parser.error(f"不明な指定: {' '.join(rest)}")
    try:
        if args.command == "new":
            create_contest(args)
            return 0
        if args.command == "run":
            return ahc.run_pahcer(find_contest(None, Path.cwd()), rest)
        contest = find_contest(args.contest, Path.cwd())
        if args.command == "test":
            return 0 if algo.check_samples(contest, args.letter, args.runtime) else 1
        print(f"クリップボードに写した。提出ページ: {algo.prepare_submission(contest, args.letter)}")
        return 0
    except AtcError as err:
        print(f"エラー: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
