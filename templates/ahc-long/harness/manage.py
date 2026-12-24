"""lock、提出の準備、順位表の記録、取り組みの解説の下書き。"""

import json
import shutil
from collections import Counter
from datetime import datetime, timedelta

from harness.core import (
    LOCK_FILE,
    ROOT,
    SCOREBOARD,
    STOP_FILE,
    HarnessError,
    Record,
    append_line,
    compute_lock,
    find_unset,
    get_snapshot,
    get_time,
    load_config,
    load_records,
    load_state,
    read_lines,
    save_state,
    verify_lock,
)
from harness.runner import build, check_source

SUBMISSIONS = ROOT / "submissions"
WRITEUP = ROOT / "writeup.md"


# ---- lock ----


def lock(practice_hours: float | None) -> None:
    """採点の設定と道具を固定し、自律の段階に入る。practice_hours は過去問の練習を続ける時間。"""
    if LOCK_FILE.exists():
        raise HarnessError("既に lock 済み")
    config = load_config()
    if practice_hours is not None and not config.is_past_contest():
        raise HarnessError("--practice は、終わったコンテストだけで使える")
    problems = find_unset(config)
    if load_state()["best"] is None:
        problems.append("最初の版がない。./ahc eval で起点を 1 本通す")
    if problems:
        raise HarnessError("lock の前に決めること\n" + "\n".join(f"- {p}" for p in problems))
    files = compute_lock()
    LOCK_FILE.write_text(json.dumps(files, indent=2) + "\n", encoding="utf-8")
    if practice_hours is not None:
        now = datetime.now().astimezone()
        end = now + timedelta(hours=practice_hours)
        save_state(practice={"start": now.isoformat(), "end": end.isoformat()})
        config = load_config()
    # hook は macOS 付属の古い Python で動き、TOML を読めない。要る値だけを JSON に写す
    save_state(end=config.end.isoformat())
    print(f"{len(files)} 個のファイルを固定した。以後、採点の設定と道具は変えられない")
    if config.is_over():
        print("開催時間は終わっている。練習で自律を続けるなら、unlock して ./ahc lock --practice <時間> を使う")
    else:
        print(f"{config.end:%m/%d %H:%M} まで続ける")


def unlock() -> None:
    LOCK_FILE.unlink(missing_ok=True)
    print("lock を外した。直したら ./ahc lock で固め直す")


def stop() -> None:
    STOP_FILE.write_text(get_time() + "\n", encoding="utf-8")
    print("STOP を置いた。./ahc worker の担当はすぐに、会話しているエージェントは返答の区切りで止まる")
    print("再開は ./ahc resume")


def resume() -> None:
    STOP_FILE.unlink(missing_ok=True)
    print("STOP を外した")


# ---- 提出 ----


def prepare_submission(experiment: str | None) -> None:
    """提出するファイルを用意する。送信は利用者が行う。"""
    verify_lock()
    target = experiment or load_state()["best"]
    if target is None:
        raise HarnessError("最良がまだない")
    snapshot = get_snapshot(target)
    check_source(snapshot)
    build(snapshot, load_config())
    SUBMISSIONS.mkdir(exist_ok=True)
    path = SUBMISSIONS / f"{datetime.now():%m%d-%H%M}_{target}.rs"
    shutil.copyfile(snapshot, path)
    record = next(r for r in load_records() if r.id == target)
    submitted = read_lines(SCOREBOARD)
    print(f"提出するファイル: {path.relative_to(ROOT)}（{path.stat().st_size:,} バイト、言語は Rust）")
    print(f"中身: {target}「{record.hypothesis}」 手元の平均 {record.mean_score:,.1f} 点、最長 {record.max_sec:.2f} 秒")
    if submitted:
        print(f"前回の提出: {submitted[-1]['experiment']}（{submitted[-1]['score']} 点）")
    print(f"提出したら: ./ahc lb {target} <点> --rank <順位>")


def record_score(experiment: str, score: str, rank: int | None) -> None:
    get_snapshot(experiment)
    append_line(SCOREBOARD, {"time": get_time(), "experiment": experiment, "score": score, "rank": rank})
    print(f"記録した: {experiment} {score} 点" + (f" {rank} 位" if rank else ""))


# ---- 解説 ----


def write_report() -> None:
    """With AI 部門の「AIを用いてどのように取り組んだか」の下書き。数字は台帳から出し、文章は人とAIで足す。"""
    config = load_config()
    records = load_records()
    if not records:
        raise HarnessError("台帳が空")
    lines = [f"# AI を用いた取り組み（{config.name.upper()}）", "", "## 使用したモデルとハーネス", ""]
    lines += ["| 種類 | 内容 |", "|---|---|"]
    agents = Counter(r.agent for r in records)
    lines.append("| 採点を通した数 | " + "、".join(f"{name} {count} 件" for name, count in agents.most_common()) + " |")
    lines.append("| ハーネス | 自作。候補と最良を同じ入力で交互に走らせ、毎回新しい seed で採否を決める |")
    lines += ["", "［使ったモデルの名前・作業時間・契約プランを書く］", "", "## 作業の流れ", ""]
    lines += summarize_progress(records)
    lines += ["", "## スコアに寄与した指示・工夫", "", "［DIRECTIVES.md の指示のうち、効いたものを書く］", ""]
    lines += read_directives()
    lines += ["", "## 提出の記録", "", "| 時刻 | 版 | 点 | 順位 |", "|---|---|---|---|"]
    lines += [
        f"| {s['time'][5:16]} | {s['experiment']} | {s['score']} | {s['rank'] or ''} |" for s in read_lines(SCOREBOARD)
    ]
    WRITEUP.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"下書きを {WRITEUP.name} に書いた。［］の所を埋め、終了から 1 週間以内に解説タブへ投稿する")


def summarize_progress(records: list[Record]) -> list[str]:
    promoted = [r for r in records if r.status == "promoted"]
    lines = [f"採点は {len(records)} 件で、最良が替わったのは {len(promoted)} 回。", ""]
    lines += ["| 時刻 | 版 | 種類 | 変えたこと | 差 |", "|---|---|---|---|---|"]
    for r in promoted:
        gain = f"{r.delta:+.3f}%" if r.against else "起点"
        lines.append(f"| {r.time[5:16]} | {r.id} | {r.kind} | {r.hypothesis} | {gain} |")
    return lines


def read_directives() -> list[str]:
    text = (ROOT / "DIRECTIVES.md").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.startswith("- ")]
