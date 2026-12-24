"""./ahc の入口。

./ahc status                                    いまの状況
./ahc try workers/sa/main.rs                    固定の入力で手早く試す
./ahc eval workers/sa/main.rs -w sa -k neighbor -m "2-opt を足す"
                                                新しい入力で最良と比べ、採否を決める
./ahc tune workers/sa/main.rs --minutes 30      印を付けた定数を調整する
./ahc worker sa --runs 10                       担当をヘッドレスで動かし続ける
./ahc submit                                    提出するファイルを用意する
./ahc lb E0012 1234567 --rank 10                順位表の結果を記録する
./ahc lock / stop / resume / writeup            段階の切り替えと、終了後の解説の下書き
"""

import argparse
import os
import sys
from pathlib import Path

from harness import manage
from harness.core import HarnessError, load_records
from harness.evaluate import KINDS, evaluate, try_cases
from harness.status import print_status
from harness.worker import run_worker


def detect_agent() -> str:
    """誰が採点を頼んだか。担当の起動では AHC_AGENT に入っている。"""
    if name := os.environ.get("AHC_AGENT"):
        return name
    if os.environ.get("CLAUDECODE"):
        return "claude"
    return "codex" if any(key.startswith("CODEX_") for key in os.environ) else "human"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ahc", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="いまの状況")

    trial = commands.add_parser("try", help="固定の入力で手早く試す。採否は決めない")
    trial.add_argument("source", type=Path)
    trial.add_argument("--seed", type=int, default=0, help="最初の入力の番号")
    trial.add_argument("--cases", type=int, default=12)
    trial.add_argument("--alone", action="store_true", help="最良と比べない")

    judge = commands.add_parser("eval", help="新しい入力で比べ、採否を決めて台帳に残す")
    judge.add_argument("source", type=Path)
    judge.add_argument("-w", "--worker", required=True, help="担当の ID")
    judge.add_argument(
        "-k", "--kind", required=True, choices=KINDS, help="\n".join(f"{k}: {v}" for k, v in KINDS.items())
    )
    judge.add_argument("-m", "--hypothesis", required=True, help="何を変え、なぜ効くと考えたか。1 行")
    judge.add_argument(
        "--against",
        default="best",
        help="比べる相手。best / own（自分の系統の最良。最初の 1 本は起点になる）/ 版の番号",
    )
    judge.add_argument("--cases", type=int, help="上限のケース数を増やす。小さな差を見分けたいとき")

    tuner = commands.add_parser("tune", help="// tune: の印を付けた定数を調整する")
    tuner.add_argument("source", type=Path)
    tuner.add_argument("--minutes", type=float, default=30)
    tuner.add_argument("--cases", type=int, default=60)

    worker = commands.add_parser("worker", help="担当をヘッドレスで動かし続ける")
    worker.add_argument("id")
    worker.add_argument("--cli", choices=["claude", "codex"], default="claude")
    worker.add_argument("--model")
    worker.add_argument("--runs", type=int, default=10, help="採点を通す件数。届くまで起動し直す")

    submit = commands.add_parser("submit", help="提出するファイルを用意する")
    submit.add_argument("experiment", nargs="?", help="省くと最良")
    board = commands.add_parser("lb", help="順位表の結果を記録する")
    board.add_argument("experiment")
    board.add_argument("score")
    board.add_argument("--rank", type=int)

    lock = commands.add_parser("lock", help="採点の設定と道具を固定し、自律の段階に入る")
    lock.add_argument("--practice", type=float, metavar="時間", help="過去問の練習で、自律を続ける時間")
    commands.add_parser("unlock", help="固定を外す。利用者だけが使う")
    commands.add_parser("stop", help="担当を止め、自律の続行をやめる")
    commands.add_parser("resume", help="stop を取り消す")
    commands.add_parser("writeup", help="終了後の解説の下書きを作る")
    return parser


def run(args: argparse.Namespace) -> int:
    match args.command:
        case "status":
            print_status()
        case "try":
            try_cases(args.source, args.seed, args.cases, args.alone)
        case "eval":
            hypothesis = " ".join(args.hypothesis.split())
            result = evaluate(args.source, args.worker, detect_agent(), args.kind, hypothesis, args.against, args.cases)
            return 1 if result.status == "invalid" else 0
        case "tune":
            # Optuna の読み込みは遅いので、使うときだけにする
            from harness.tune import tune  # noqa: PLC0415

            tune(args.source, args.minutes, args.cases)
        case "worker":
            run_worker(args.id, args.cli, args.runs, args.model)
        case "submit":
            manage.prepare_submission(args.experiment)
        case "lb":
            manage.record_score(args.experiment, args.score, args.rank)
        case "writeup":
            manage.write_report()
        case "lock":
            manage.lock(args.practice)
        case "unlock" | "stop" | "resume":
            getattr(manage, args.command)()
    return 0


def main() -> int:
    # 起動時に台帳を読み、壊れた行があればどの操作よりも先に止める
    args = build_parser().parse_args()
    try:
        load_records()
        return run(args)
    except HarnessError as err:
        print(f"エラー: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
