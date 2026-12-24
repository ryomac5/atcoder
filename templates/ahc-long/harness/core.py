"""設定・台帳・保護の照合。ほかのモジュールはここだけを通してファイルに触る。"""

import fcntl
import hashlib
import json
import os
import time
import tomllib
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
REGISTRY = ROOT / "registry"
LEDGER = REGISTRY / "experiments.jsonl"
SNAPSHOTS = REGISTRY / "snapshots"
RESULTS = REGISTRY / "results"
SCOREBOARD = REGISTRY / "leaderboard.jsonl"
STATE = REGISTRY / "state.json"
LOCK_FILE = ROOT / "harness.lock"
STOP_FILE = ROOT / "STOP"
BEST_SOURCE = ROOT / "src" / "main.rs"
WORKERS = ROOT / "workers"
# 公式ツールの写し。手で pahcer run を回すと ./vis は作り直されるので、採点には使わない
BIN = ROOT / "harness" / "bin"

# lock の対象。採点の結果を変えられるものと、規則の文書
LOCKED = [
    "ahc",
    "harness.toml",
    "harness/**/*.py",
    "prompts/*.md",
    "pahcer_config.toml",
    "PROGRAM.md",
    "Cargo.toml",
    "Cargo.lock",
    "tools/Cargo.toml",
    "tools/src/**/*.rs",
    "harness/bin/*",
    ".claude/settings.json",
    ".codex/hooks.json",
]

WAIT_NOTICE_SEC = 60


class HarnessError(Exception):
    """理由だけを見せて終わる失敗。"""


# ---- 設定 ----


@dataclass(frozen=True)
class Rule:
    """採否の線。途中で何度も見ても誤採用が 3% 前後に収まる組み合わせを、模擬実験で選んである。"""

    z_keep: float
    z_early: float
    give_up: float


@dataclass(frozen=True)
class Config:
    name: str
    # 練習では、lock からの時間に置き換わる
    start: datetime
    end: datetime
    official_end: datetime
    division_with_ai: str
    objective: str
    scoring: str
    time_limit_sec: float
    interactive: bool
    threads: int
    clock_scale: float
    minutes: float
    rule: Rule

    def is_over(self) -> bool:
        return datetime.now().astimezone() >= self.end

    def is_past_contest(self) -> bool:
        return datetime.now().astimezone() >= self.official_end

    def progress(self) -> float:
        """開催時間のうち過ぎた割合。"""
        passed = (datetime.now().astimezone() - self.start) / (self.end - self.start)
        return min(1.0, max(0.0, passed))


def load_config(path: Path = ROOT / "harness.toml") -> Config:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    contest, problem, run, judge = raw["contest"], raw["problem"], raw["run"], raw["judge"]
    practice = load_state().get("practice") or contest
    return Config(
        name=contest["name"],
        start=datetime.fromisoformat(practice["start"]),
        end=datetime.fromisoformat(practice["end"]),
        official_end=datetime.fromisoformat(contest["end"]),
        division_with_ai=contest["division_with_ai"],
        objective=problem["objective"],
        scoring=problem["scoring"],
        time_limit_sec=float(problem["time_limit_sec"]),
        interactive=problem["interactive"],
        threads=run["threads"],
        clock_scale=float(run["clock_scale"]),
        minutes=float(judge["minutes"]),
        rule=Rule(float(judge["z_keep"]), float(judge["z_early"]), float(judge["give_up"])),
    )


def find_unset(config: Config) -> list[str]:
    """lock の前に決めておくべきなのに、まだ空の設定。"""
    problems = []
    # 過去問の練習には部門がない
    if not config.division_with_ai and not config.is_past_contest():
        problems.append("contest.division_with_ai: With AI 部門を選んだ日付。利用者に確かめて書く")
    if config.objective not in ("max", "min"):
        problems.append("problem.objective: max か min")
    if config.scoring not in ("absolute", "relative"):
        problems.append("problem.scoring: absolute（得点の和）か relative（ケースごとの比や順位）")
    if config.time_limit_sec <= 0:
        problems.append("problem.time_limit_sec: 問題の実行時間制限（秒）")
    return problems


# ---- 台帳 ----


@dataclass
class Record:
    id: str
    time: str
    worker: str
    agent: str
    kind: str
    hypothesis: str
    against: str | None
    source_hash: str
    source_bytes: int
    # promoted: 最良になった / branch: 自分の系統の最良になった / discard: 不採用 / invalid: 採点できない
    status: str = "invalid"
    reason: str = ""
    n: int = 0
    delta: float = 0.0
    se: float = 0.0
    z: float = 0.0
    win: int = 0
    draw: int = 0
    lose: int = 0
    mean_score: float = 0.0
    max_sec: float = 0.0
    elapsed_sec: float = 0.0
    load: float = field(default_factory=lambda: round(os.getloadavg()[0], 1))


def read_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_records() -> list[Record]:
    return [Record(**line) for line in read_lines(LEDGER)]


def append_line(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(data, ensure_ascii=False) + "\n")


def append_record(record: Record) -> None:
    append_line(LEDGER, asdict(record))


def load_state() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"best": None, "next_seed": 1_000_000}


def save_state(**changes: object) -> dict:
    state = {**load_state(), **changes}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    # 途中で落ちても壊れた状態を残さないよう、書き終えてから置き換える
    draft = STATE.with_suffix(".tmp")
    draft.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    draft.replace(STATE)
    return state


def get_snapshot(experiment: str) -> Path:
    path = SNAPSHOTS / f"{experiment}.rs"
    if not path.exists():
        raise HarnessError(f"{experiment} のソースがない")
    return path


def hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def get_time() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---- 保護 ----


def compute_lock() -> dict[str, str]:
    files = sorted({p for pattern in LOCKED for p in ROOT.glob(pattern) if p.is_file()})
    return {str(p.relative_to(ROOT)): hash_file(p) for p in files}


def verify_lock() -> None:
    """lock の後に、採点に関わるファイルが変わっていないことを確かめる。"""
    if not LOCK_FILE.exists():
        return
    expected = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    actual = compute_lock()
    changed = sorted(p for p in expected.keys() | actual.keys() if expected.get(p) != actual.get(p))
    if changed:
        raise HarnessError(
            "lock の後に変わったファイルがある: " + ", ".join(changed[:10]) + "\n"
            "採点の前提が崩れているので止めた。元に戻すか、利用者に ./ahc unlock を頼む"
        )


@contextmanager
def hold_machine(label: str) -> Generator[None]:
    """計算機を 1 つの採点だけに使わせる。同時に走ると、時間で打ち切る解の点が狂う。"""
    WORK.mkdir(exist_ok=True)
    with (WORK / "machine.lock").open("a+", encoding="utf-8") as file:
        waited = 0
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if waited % WAIT_NOTICE_SEC == 0:
                    file.seek(0)
                    print(f"待っている（{waited // 60} 分）: {file.read().strip()} が計算機を使っている", flush=True)
                touch_heartbeat()
                time.sleep(2)
                waited += 2
        file.seek(0)
        file.truncate()
        file.write(f"{label}（{get_time()} から）")
        file.flush()
        try:
            yield
        finally:
            file.truncate(0)


def touch_heartbeat() -> None:
    """採点や順番待ちの間も動いていることを、担当の見張りに知らせる。"""
    beat = os.environ.get("AHC_HEARTBEAT")
    if beat:
        Path(beat).touch()
