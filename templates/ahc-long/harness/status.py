"""いまの状況の要約。会話が切れても、これと notes.md だけで続きから始められるようにする。"""

import os
from collections import Counter
from datetime import datetime, timedelta

from harness.core import (
    LOCK_FILE,
    SCOREBOARD,
    STOP_FILE,
    WORK,
    WORKERS,
    Config,
    Record,
    find_unset,
    get_snapshot,
    load_config,
    load_records,
    load_state,
    read_lines,
)
from harness.runner import MAX_SOURCE_BYTES

RECENT = 8

# 最良が替わらない採点がこの数を超えたら、同じ場所を回っているとみなす
STALL = 12
# 定数の調整は終盤の仕事。開催時間のこの割合までは、多すぎれば注意する
PARAM_FROM = 0.7
# 最良がこの回数替わるごとに、不要になった処理を削る
CLEANUP_EVERY = 10
SIZE_WARNING = 0.8
SUBMIT_REMINDER = timedelta(hours=12)


def count_stall(records: list[Record]) -> int:
    """最後に最良が替わってからの採点の数。動かなかったものは数えない。"""
    count = 0
    for record in reversed(records):
        if record.status == "promoted":
            break
        count += record.status in ("discard", "branch")
    return count


def list_workers() -> list[str]:
    """いま動いている担当。"""
    alive = []
    for path in sorted((WORK / "workers").glob("*.pid")):
        try:
            os.kill(int(path.read_text(encoding="utf-8")), 0)
        except (ValueError, ProcessLookupError):
            continue
        except PermissionError:
            pass  # sandbox の外で動いている。生きてはいる
        alive.append(path.stem)
    return alive


def list_advice(config: Config, records: list[Record]) -> list[str]:
    """数字から言える注意だけを出す。何を試すかは、読んだ側が決める。"""
    advice = []
    judged = [r for r in records if r.status != "invalid"]
    promoted = [r for r in records if r.status == "promoted"]
    recent = judged[-RECENT:]
    stall = count_stall(records)
    if stall >= STALL:
        advice.append(
            f"最良が {stall} 件替わっていない。いまの解法の前提を疑う担当を出す（prompts/skeptic.md）。"
            "同じ系統の微調整を続けない"
        )
    params = sum(r.kind == "param" for r in recent)
    if len(recent) >= 4 and params * 2 >= len(recent) and config.progress() < PARAM_FROM:
        advice.append(f"直近 {len(recent)} 件のうち {params} 件が定数の調整。構造・近傍・評価の案を先に試す")
    cleaned = [i for i, r in enumerate(promoted) if r.kind == "cleanup"]
    if len(promoted) - (cleaned[-1] + 1 if cleaned else 0) > CLEANUP_EVERY:
        advice.append("最良が 10 回以上替わった。効かなくなった処理を 1 つずつ外して測る（--kind cleanup）")
    if promoted and promoted[-1].source_bytes > MAX_SOURCE_BYTES * SIZE_WARNING:
        advice.append(f"最良のソースが {promoted[-1].source_bytes:,} バイト。上限は {MAX_SOURCE_BYTES:,} バイト")
    advice += advise_submission(config, promoted)
    return advice


def advise_submission(config: Config, promoted: list[Record]) -> list[str]:
    if not promoted or config.is_over():
        return []
    submitted = read_lines(SCOREBOARD)
    if not submitted:
        return ["まだ提出がない。動く版を早めに提出し、手元の点と合うかを確かめるよう利用者に頼む"]
    last = submitted[-1]
    waited = datetime.now().astimezone() - datetime.fromisoformat(last["time"])
    if last["experiment"] != promoted[-1].id and waited > SUBMIT_REMINDER:
        return [f"前回の提出（{last['experiment']}）から最良が替わった。./ahc submit で用意して利用者に頼む"]
    return []


def format_record(record: Record) -> str:
    result = (
        f"Δ{record.delta:+.3f}% z={record.z:+.1f} n={record.n}" if record.against and record.n else record.reason[:40]
    )
    return (
        f"  {record.id} {record.worker:<10} {record.kind:<10} {record.status:<8} {result:<30} {record.hypothesis[:60]}"
    )


def print_status() -> None:
    config = load_config()
    records = load_records()
    state = load_state()
    left = config.end - datetime.now().astimezone()
    remaining = f"残り {left.days} 日 {left.seconds // 3600} 時間" if left > timedelta(0) else "開催時間は終わっている"
    stage = "自律" if LOCK_FILE.exists() else "準備中（lock 前）"
    print(f"{config.name}  {stage}  {remaining}{'  STOP がある' if STOP_FILE.exists() else ''}")
    if not LOCK_FILE.exists():
        for item in find_unset(config):
            print(f"  未設定: {item}")
    if state["best"]:
        best = next(r for r in records if r.id == state["best"])
        print(
            f"最良: {best.id}（{best.worker}、{best.hypothesis[:60]}）平均 {best.mean_score:,.1f} 点、"
            f"最長 {best.max_sec:.2f} 秒、{get_snapshot(best.id).stat().st_size:,} バイト"
        )
    for line in read_lines(SCOREBOARD)[-3:]:
        rank = f"{line['rank']} 位" if line["rank"] else "順位なし"
        print(f"提出: {line['experiment']}  {line['score']} 点  {rank}  {line['time'][5:16]}")
    tally = Counter(r.status for r in records)
    print("採点: " + "、".join(f"{name} {count}" for name, count in tally.items()) if records else "採点はまだない")
    kinds: dict[str, list[Record]] = {}
    for record in records:
        kinds.setdefault(record.kind, []).append(record)
    for kind, group in kinds.items():
        won = [r for r in group if r.status == "promoted" and r.against]
        print(f"  {kind:<10} {len(group):>3} 件、採用 {len(won)}、積み上げ {sum(r.delta for r in won):+.3f}%")
    if records:
        print(f"直近 {min(RECENT, len(records))} 件:")
        print("\n".join(format_record(r) for r in records[-RECENT:]))
    alive = list_workers()
    print("動いている担当: " + (", ".join(alive) or "なし"))
    folders = sorted(p.name for p in WORKERS.iterdir() if p.is_dir() and not p.name.startswith("_"))
    if folders:
        print("担当のフォルダ: " + ", ".join(folders))
    for item in list_advice(config, records):
        print(f"注意: {item}")
