"""採点の窓口。候補と基準を同じ入力で交互に走らせ、採否を決めて台帳に残す。"""

import json
import math
import os
import shutil
import subprocess
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from statistics import fmean

from harness.core import (
    BEST_SOURCE,
    LOCK_FILE,
    RESULTS,
    ROOT,
    SNAPSHOTS,
    WORK,
    Config,
    HarnessError,
    Record,
    append_record,
    find_unset,
    get_snapshot,
    get_time,
    hash_file,
    hold_machine,
    load_config,
    load_records,
    load_state,
    save_state,
    verify_lock,
)
from harness.judge import Summary, decide, decide_simpler, measure_diffs, summarize
from harness.runner import Case, build, check_source, make_inputs, run_cases

KINDS = {
    "structure": "解の表し方や問題の分け方を変える",
    "neighbor": "近傍や遷移を足す・変える",
    "evaluation": "評価関数を変える",
    "speed": "同じ結果を速く出す",
    "param": "定数だけを変える",
    "cleanup": "不要な処理を削る。短くなり、悪化の兆しがなければ採る",
}

# 上限のケース数。短い問題で回しすぎず、長い問題でも統計が成り立つ範囲に収める
CASES_RANGE = (150, 2000)

# 1 回の pahcer で各スレッドに割り当てるケース数。小さいほど、計算機の揺れが候補と基準に同じようにかかる
ROUNDS_PER_BLOCK = 2

# 系統の起点になる版で、壊れていないことを確かめるケース数
BASELINE_CASES = 30

# 制限時間を超えたケースを、ほかに何も走らせずに確かめ直す数
RECHECK_CASES = 3

SHOWN_CASES = 5


def count_limit(config: Config, requested: int | None) -> int:
    """採点の上限のケース数。config の時間から決める。増やす指定だけを受け付ける。"""
    low, high = CASES_RANGE
    planned = int(config.minutes * 60 * config.threads / (2 * config.time_limit_sec))
    planned = min(high, max(low, planned))
    if requested is not None and requested < planned:
        raise HarnessError(f"--cases は {planned} 以上にする。少ないケースで採否を決めない")
    return requested or planned


@contextmanager
def freeze_source(source: Path) -> Generator[Path]:
    """頼まれた時点のソースの写し。順番を待つ間に、担当が次の案へ書き換えても混ざらない。"""
    if not source.is_file():
        raise HarnessError(f"ソースがない: {source}")
    frozen = WORK / "queue" / f"{os.getpid()}.rs"
    frozen.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, frozen)
    try:
        yield frozen
    finally:
        frozen.unlink()


# ---- eval ----


def evaluate(
    source: Path,
    worker: str,
    agent: str,
    kind: str,
    hypothesis: str,
    against: str,
    requested: int | None,
) -> Record:
    config = load_config()
    unset = find_unset(config)
    if unset:
        raise HarnessError("harness.toml に空の設定がある\n" + "\n".join(f"- {u}" for u in unset))
    verify_lock()
    limit = count_limit(config, requested)
    with freeze_source(source) as frozen, hold_machine(f"{worker} の採点「{hypothesis}」"):
        records = load_records()
        base_id = find_base(records, worker, against)
        check_new(records, frozen, base_id, kind)
        record = Record(
            id=f"E{len(records) + 1:04d}",
            time=get_time(),
            worker=worker,
            agent=agent,
            kind=kind,
            hypothesis=hypothesis,
            against=base_id,
            source_hash=hash_file(frozen),
            source_bytes=frozen.stat().st_size,
        )
        SNAPSHOTS.mkdir(parents=True, exist_ok=True)
        snapshot = SNAPSHOTS / f"{record.id}.rs"
        shutil.copyfile(frozen, snapshot)
        print(f"{record.id}: {hypothesis}（{f'{base_id} と比べる' if base_id else '系統の起点'}）", flush=True)
        started = time.monotonic()
        try:
            check_source(snapshot)
            binary = build(snapshot, config)
            if base_id is None:
                judge_baseline(record, config, binary)
            else:
                judge_candidate(record, config, binary, base_id, limit)
        except HarnessError as err:
            record.status, record.reason = "invalid", str(err)
        record.elapsed_sec = round(time.monotonic() - started, 1)
        append_record(record)
        if record.status == "promoted":
            promote(record, snapshot)
        restore_best()
    print_result(record)
    return record


def find_base(records: list[Record], worker: str, against: str) -> str | None:
    """比べる相手。None なら系統の起点で、比べずに残す。"""
    if against == "best":
        return load_state()["best"]
    if against == "own":
        own = [r.id for r in records if r.worker == worker and r.status in ("promoted", "branch")]
        return own[-1] if own else None
    get_snapshot(against)
    return against


def check_new(records: list[Record], source: Path, base_id: str | None, kind: str) -> None:
    """同じソースの採点のやり直しを断る。当たるまで引き直すと、偶然の採用になる。"""
    digest = hash_file(source)
    same = next((r for r in records if r.source_hash == digest and r.against == base_id), None)
    if same:
        raise HarnessError(f"{same.id} と同じソースを、同じ相手と比べようとしている。結果: {same.status} {same.reason}")
    if kind == "cleanup" and base_id and source.stat().st_size >= get_snapshot(base_id).stat().st_size:
        raise HarnessError("cleanup は、基準より短いソースにだけ使う")


def judge_baseline(record: Record, config: Config, binary: Path) -> None:
    """系統の起点。壊れていないことだけを確かめる。最良があれば、いまの差も測っておく。"""
    seeds = take_seeds(BASELINE_CASES)
    inputs = make_inputs(seeds, WORK / "eval" / "inputs")
    cases = run_cases(config, binary, inputs, WORK / "eval" / "cand", 0, BASELINE_CASES)
    check_cases(record, config, binary, inputs, cases)
    record.n = len(cases)
    record.mean_score = fmean(c.score for c in cases)
    record.max_sec = round(max(c.sec for c in cases), 3)
    best = load_state()["best"]
    if best is None:
        record.status, record.reason = "promoted", "最初の版"
        return
    best_cases = run_cases(config, build(get_snapshot(best), config), inputs, WORK / "eval" / "base", 0, BASELINE_CASES)
    save_cases(record, seeds, best_cases, cases)
    summary = compare(config, best_cases, cases)
    gap = f"最良の {best} との差は {summary.delta:+.2f}% ± {summary.se:.2f}" if summary else "最良とは比べられなかった"
    record.status, record.reason = "branch", f"新しい系統の起点。{gap}"


def judge_candidate(record: Record, config: Config, binary: Path, base_id: str, limit: int) -> None:
    """候補と基準を短い区切りで交互に走らせ、決着がついた所で止める。"""
    base_binary = build(get_snapshot(base_id), config)
    seeds = take_seeds(limit)
    inputs = make_inputs(seeds, WORK / "eval" / "inputs")
    block = config.threads * ROUNDS_PER_BLOCK
    base_cases: list[Case] = []
    cand_cases: list[Case] = []
    verdict, summary = None, None
    for start in range(0, limit, block):
        end = min(start + block, limit)
        # 順番の有利不利が片方に寄らないよう、先に走らせる側を入れ替える
        order = [("base", base_binary, base_cases), ("cand", binary, cand_cases)]
        for name, target, cases in order if (start // block) % 2 == 0 else order[::-1]:
            cases.extend(run_cases(config, target, inputs, WORK / "eval" / name, start, end))
        check_cases(record, config, binary, inputs, cand_cases[start:])
        summary = compare(config, base_cases, cand_cases)
        if summary is None:
            continue
        verdict = judge(record, config, summary, limit)
        if verdict:
            break
        if (start // block) % 5 == 4:
            print(f"  {summary}", flush=True)
    if summary is None:
        raise HarnessError(f"基準の {base_id} がどのケースでも点を出せず、比べられない")
    # 基準が落ちた入力があると、上限まで回しても数が届かない。集まった分で決める
    verdict = verdict or judge(record, config, summary, summary.n)

    save_cases(record, seeds, base_cases, cand_cases)
    record.n, record.delta, record.se = summary.n, round(summary.delta, 5), round(summary.se, 5)
    record.z = round(summary.z, 3) if math.isfinite(summary.z) else math.copysign(99.0, summary.z)
    record.win, record.draw, record.lose = summary.win, summary.draw, summary.lose
    record.mean_score = fmean(c.score for c in cand_cases)
    record.max_sec = round(max(c.sec for c in cand_cases), 3)
    if verdict == "drop":
        record.status = "discard"
        record.reason = "良くなったと言えない" if summary.z > -2 else "悪くなった"
    elif base_id == load_state()["best"]:
        cleaned = record.kind == "cleanup"
        record.status, record.reason = "promoted", "短くして、悪化の兆しがない" if cleaned else "最良より良い"
    else:
        record.status, record.reason = "branch", f"{base_id} より良い。最良とはまだ比べていない"


def judge(record: Record, config: Config, summary: Summary, limit: int) -> str | None:
    if record.kind == "cleanup":
        return decide_simpler(summary, limit)
    return decide(summary, limit, config.rule)


def compare(config: Config, base: list[Case], cand: list[Case]) -> Summary | None:
    # 基準が落ちた入力は比べられない。候補の失敗は、ここに来る前に不採用にしている
    pairs = [(b.score, c.score) for b, c in zip(base, cand, strict=True) if b.ok]
    if len(pairs) < 2:
        return None
    diffs = measure_diffs([b for b, _ in pairs], [c for _, c in pairs], config.objective, config.scoring)
    return summarize(diffs)


def check_cases(record: Record, config: Config, binary: Path, inputs: Path, cases: list[Case]) -> None:
    """1 件でも点が出なければ不採用にする。時間切れは、負荷のせいでないことを確かめてから決める。"""
    failed = [c for c in cases if not c.ok]
    if failed:
        kept = keep_failures(record, inputs, failed)
        raise HarnessError(f"{len(failed)} 件で点が出ない（{failed[0].error}）。入力と stderr は {kept}")
    slow = sorted((c for c in cases if c.sec > config.time_limit_sec), key=lambda c: -c.sec)[:RECHECK_CASES]
    for case in slow:
        again = run_cases(config, binary, inputs, WORK / "eval" / "recheck", case.seed, case.seed + 1, threads=1)[0]
        if again.sec > config.time_limit_sec:
            kept = keep_failures(record, inputs, [case])
            raise HarnessError(f"制限時間を超える（{again.sec:.2f} 秒 > {config.time_limit_sec:g} 秒）。入力は {kept}")


def keep_failures(record: Record, inputs: Path, failed: list[Case]) -> str:
    folder = WORK / "failed" / record.id
    folder.mkdir(parents=True, exist_ok=True)
    for case in failed[:SHOWN_CASES]:
        shutil.copy2(inputs / f"{case.seed:04d}.txt", folder / f"{case.seed:04d}.in.txt")
        error = WORK / "eval" / "cand" / "err" / f"{case.seed:04d}.txt"
        if error.exists():
            shutil.copy2(error, folder / f"{case.seed:04d}.err.txt")
    return str(folder.relative_to(ROOT))


def take_seeds(count: int) -> list[int]:
    """まだ一度も使っていない seed を取る。毎回新しい入力で決めるので、特定の入力への合わせ込みが起きない。"""
    first = load_state()["next_seed"]
    save_state(next_seed=first + count)
    return list(range(first, first + count))


def save_cases(record: Record, seeds: list[int], base: list[Case], cand: list[Case]) -> None:
    rows = [
        {"seed": seed, "base": b.score, "cand": c.score, "base_sec": round(b.sec, 3), "cand_sec": round(c.sec, 3)}
        for seed, b, c in zip(seeds, base, cand, strict=False)
    ]
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{record.id}.json").write_text(json.dumps(rows) + "\n", encoding="utf-8")


def promote(record: Record, snapshot: Path) -> None:
    """最良を入れ替える。pahcer の履歴にも残し、利用者が pahcer list で推移を見られるようにする。"""
    shutil.copyfile(snapshot, BEST_SOURCE)
    save_state(best=record.id, promoted_at=record.time)
    if LOCK_FILE.exists():
        print("  最良が替わった。固定の入力での点を pahcer に記録している", flush=True)
        comment = f"{record.id} {record.hypothesis}"
        done = subprocess.run(["pahcer", "run", "-c", comment], cwd=ROOT, capture_output=True, text=True, check=False)
        if done.returncode != 0:
            print(f"  pahcer に記録できなかった。採否には影響しない\n{done.stderr[-1000:]}")


def restore_best() -> None:
    """src/main.rs が最良と違っていたら、台帳の写しから戻す。ほかの採点の入れ替えとぶつからないよう、錠の中で呼ぶ。"""
    best = load_state()["best"]
    if best and hash_file(BEST_SOURCE) != hash_file(get_snapshot(best)):
        shutil.copyfile(get_snapshot(best), BEST_SOURCE)
        print(f"  src/main.rs を最良の {best} に戻した", flush=True)


def print_result(record: Record) -> None:
    print(f"{record.id}: {record.status} — {record.reason}")
    if record.n and record.against:
        z = f"z={record.z:+.2f}"
        print(
            f"  Δ={record.delta:+.4f}% ± {record.se:.4f}（{z}、{record.n} ケース、"
            f"勝{record.win} 分{record.draw} 敗{record.lose}）"
        )
    if record.n:
        print(f"  平均 {record.mean_score:,.1f} 点、最長 {record.max_sec:.2f} 秒、採点に {record.elapsed_sec:.0f} 秒")
    if record.against and (RESULTS / f"{record.id}.json").exists():
        print(f"  ケースごとの点: registry/results/{record.id}.json")


# ---- try ----


def try_cases(source: Path, start: int, count: int, alone: bool) -> None:
    """固定の入力で手早く試す。台帳に残らず、採否も決めない。"""
    config = load_config()
    verify_lock()
    check_source(source)
    if config.time_limit_sec <= 0:
        raise HarnessError("harness.toml の problem.time_limit_sec が空")
    inputs = ROOT / "tools" / "in"
    end = min(start + count, len(list(inputs.glob("*.txt"))))
    best = load_state()["best"]
    outputs = WORK / "try" / source.resolve().parent.name
    with freeze_source(source) as frozen, hold_machine(f"{source} の試走"):
        binary = build(frozen, config)
        base_binary = None if alone or best is None else build(get_snapshot(best), config)
        cand: list[Case] = []
        base: list[Case] = []
        for low in range(start, end, config.threads):
            high = min(low + config.threads, end)
            cand += run_cases(config, binary, inputs, outputs, low, high)
            if base_binary:
                base += run_cases(config, base_binary, inputs, WORK / "try" / "best", low, high)
    print("seed        点    秒" + ("        最良      差" if base else ""))
    for i, case in enumerate(cand):
        line = f"{case.seed:04d} {case.score:>9,} {case.sec:5.2f}"
        if base and base[i].ok and case.ok:
            diff = measure_diffs([base[i].score], [case.score], config.objective, "relative")[0]
            line += f" {base[i].score:>11,} {diff:+7.2f}%"
        print(line + (f"  {case.error.splitlines()[0]}" if case.error else ""))
    summary = compare(config, base, cand) if base and all(c.ok for c in cand) and config.scoring else None
    if summary:
        print(f"{best} との比較: {summary}")
    print(f"出力と stderr: {outputs.relative_to(ROOT)}/out, {outputs.relative_to(ROOT)}/err")
    print("この数字で採否を決めない。残したい変更は ./ahc eval にかける")
