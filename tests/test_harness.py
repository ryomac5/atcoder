"""自律ハーネスの流れ。偽の cargo・gen・pahcer を置き、本物の ./ahc を動かす。

候補のソースに「fake: mean=1000 sd=5 sec=1.0」と書くと、偽の pahcer がその分布の点を返す。
"""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

FAKE_CARGO = """#!/bin/sh
grep -q 'compile error' src/main.rs && { echo 'error: boom' >&2; exit 101; }
mkdir -p "$CARGO_TARGET_DIR/release"
{ echo '#!/bin/sh'; echo 'exit 0'; cat src/main.rs; } > "$CARGO_TARGET_DIR/release/main"
chmod +x "$CARGO_TARGET_DIR/release/main"
"""

FAKE_GEN = f"""#!{sys.executable} -IS
import os, sys
os.makedirs("in", exist_ok=True)
for i, seed in enumerate(open(sys.argv[1])):
    open(f"in/{{i:04d}}.txt", "w").write(seed)
"""

FAKE_PAHCER = f"""#!{sys.executable} -IS
import json, random, re, sys, tomllib
if "--setting-file" not in sys.argv:
    sys.exit(0)
path = sys.argv[sys.argv.index("--setting-file") + 1]
test = tomllib.load(open(path, "rb"))["test"]
step = test["test_steps"][0]
source = open(step["program"]).read()
spec = dict(re.findall(r"(\\w+)=([\\w.-]+)", re.search(r"fake: (.*)", source)[1]))
for number in range(test["start_seed"], test["end_seed"]):
    seed = open(step["stdin"].replace("{{SEED04}}", f"{{number:04d}}")).read().strip()
    level = random.Random(seed).gauss(0, 300)
    noise = random.Random(seed + source).gauss(0, float(spec["sd"]))
    failed = "fail" in spec and random.Random(seed).random() < float(spec["fail"])
    score = 0 if failed else round(float(spec["mean"]) * 10 + level + noise * 10)
    print(json.dumps({{"progress": 1, "seed": number, "score": score, "relative_score": 0,
        "execution_time": float(spec.get("sec", 1)), "error_message": "Wrong Answer" if failed else ""}}))
"""

PAHCER_CONFIG = """
[general]
version = "0.4.0"
[problem]
problem_name = "ahc999"
objective = "Max"
score_regex = 'Score = (?P<score>\\d+)'
[test]
start_seed = 0
end_seed = 100
threads = 4
out_dir = "./pahcer"
compile_steps = []
[[test.test_steps]]
program = "./main"
args = []
stdin = "./tools/in/{SEED04}.txt"
stdout = "./tools/out/{SEED04}.txt"
stderr = "./tools/err/{SEED04}.txt"
measure_time = true
[[test.test_steps]]
program = "./vis"
args = ["./tools/in/{SEED04}.txt", "./tools/out/{SEED04}.txt"]
measure_time = false
"""


class Arena:
    """1 回の試験で使うコンテストのフォルダ。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        shutil.copytree(REPO / "templates" / "ahc-long", root, ignore=shutil.ignore_patterns("__pycache__"))
        settings = (root / "harness.toml").read_text(encoding="utf-8")
        values = {"NAME": "ahc999", "START": "2026-01-01T00:00:00+09:00", "END": "2099-01-01T00:00:00+09:00"}
        values |= {"OBJECTIVE": "max", "SCORING": "relative", "TIME_LIMIT": "2", "INTERACTIVE": "false", "THREADS": "4"}
        for key, value in values.items():
            settings = settings.replace("{{" + key + "}}", value)
        settings = settings.replace('division_with_ai = ""', 'division_with_ai = "2026-01-01"')
        # 上限を 180 ケースにして、試験を速くする
        settings = settings.replace("minutes = 15", "minutes = 3")
        (root / "harness.toml").write_text(settings, encoding="utf-8")
        (root / "pahcer_config.toml").write_text(PAHCER_CONFIG, encoding="utf-8")
        (root / "tools" / "in").mkdir(parents=True)
        self.tools = root.parent / "fake-bin"
        self.tools.mkdir()
        (root / "harness" / "bin").mkdir()
        for path, text in [
            (self.tools / "cargo", FAKE_CARGO),
            (self.tools / "pahcer", FAKE_PAHCER),
            (root / "harness" / "bin" / "gen", FAKE_GEN),
        ]:
            path.write_text(text, encoding="utf-8")
            path.chmod(0o755)

    def start(self, *args: str) -> subprocess.Popen[str]:
        path = f"{self.tools}{os.pathsep}{os.environ['PATH']}"
        return subprocess.Popen(
            [sys.executable, "-m", "harness.cli", *args],
            cwd=self.root,
            env={**os.environ, "PATH": path, "PYTHONPATH": str(self.root)},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        process = self.start(*args)
        out, err = process.communicate()
        return subprocess.CompletedProcess(process.args, process.returncode, out, err)

    def write(self, worker: str, spec: str) -> str:
        source = self.root / "workers" / worker / "main.rs"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(f"// fake: {spec}\nfn main() {{}}\n", encoding="utf-8")
        return str(source)

    def evaluate(self, worker: str, spec: str, *extra: str, kind: str = "structure") -> dict:
        done = self.run("eval", self.write(worker, spec), "-w", worker, "-k", kind, "-m", spec, *extra)
        assert done.returncode in (0, 1), done.stderr
        return self.records()[-1]

    def records(self) -> list[dict]:
        ledger = self.root / "registry" / "experiments.jsonl"
        return [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]

    def best(self) -> str:
        return json.loads((self.root / "registry" / "state.json").read_text(encoding="utf-8"))["best"]


@pytest.fixture
def arena(tmp_path: Path) -> Arena:
    arena = Arena(tmp_path / "ahc999")
    assert arena.evaluate("base", "mean=1000 sd=5")["status"] == "promoted"
    return arena


def test_better_candidate_becomes_best(arena: Arena) -> None:
    record = arena.evaluate("sa", "mean=1010 sd=5")
    assert record["status"] == "promoted"
    assert record["n"] < 150
    assert arena.best() == record["id"]
    assert "mean=1010" in (arena.root / "src" / "main.rs").read_text(encoding="utf-8")


def test_worse_and_equal_candidates_are_discarded(arena: Arena) -> None:
    worse = arena.evaluate("sa", "mean=990 sd=5")
    assert (worse["status"], worse["reason"]) == ("discard", "悪くなった")
    assert worse["n"] <= 30
    # 同じ性能の候補は 3% ほど偶然で通る。その割合は test_judge で見るので、ここは流れだけを確かめる
    assert arena.evaluate("sa", "mean=1000 sd=5 variant=2")["status"] == "discard"
    assert arena.best() == "E0001"


def test_best_source_is_restored_after_manual_edit(arena: Arena) -> None:
    best = arena.root / "src" / "main.rs"
    original = best.read_text(encoding="utf-8")
    best.write_text("fn main() {}\n", encoding="utf-8")
    arena.evaluate("sa", "mean=990 sd=5")
    assert best.read_text(encoding="utf-8") == original


def test_single_failure_rejects_candidate(arena: Arena) -> None:
    record = arena.evaluate("sa", "mean=2000 sd=5 fail=0.1")
    assert record["status"] == "invalid"
    assert "点が出ない" in record["reason"]
    assert list((arena.root / "work" / "failed" / record["id"]).glob("*.in.txt"))


def test_time_limit_and_compile_error_reject_candidate(arena: Arena) -> None:
    assert "制限時間を超える" in arena.evaluate("sa", "mean=2000 sd=5 sec=2.4")["reason"]
    assert "コンパイルできない" in arena.evaluate("sa", "mean=2000 sd=5 // compile error")["reason"]
    assert arena.best() == "E0001"


def test_same_source_cannot_be_retried(arena: Arena) -> None:
    arena.evaluate("sa", "mean=1000 sd=5 variant=1")
    again = arena.run("eval", str(arena.root / "workers/sa/main.rs"), "-w", "sa", "-k", "param", "-m", "もう一度")
    assert again.returncode == 2
    assert "同じソース" in again.stderr
    assert len(arena.records()) == 2


def test_source_is_fixed_when_evaluation_is_requested(arena: Arena) -> None:
    """順番を待つ間に書き換えられても、頼まれた時点の版を採点する。"""
    source = Path(arena.write("sa", "mean=1010 sd=5"))
    requested = source.read_text(encoding="utf-8")
    lock = arena.root / "work" / "machine.lock"
    with lock.open("a+", encoding="utf-8") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        waiting = arena.start("eval", str(source), "-w", "sa", "-k", "structure", "-m", "待たされる版")
        while not list((arena.root / "work" / "queue").glob("*.rs")):
            time.sleep(0.05)
        source.write_text("// fake: mean=1 sd=1\nfn main() {}\n", encoding="utf-8")
    out, _ = waiting.communicate(timeout=60)
    assert "promoted" in out
    assert (arena.root / "registry" / "snapshots" / "E0002.rs").read_text(encoding="utf-8") == requested
    assert not list((arena.root / "work" / "queue").glob("*.rs"))


def test_own_line_grows_without_touching_best(arena: Arena) -> None:
    first = arena.evaluate("beam", "mean=500 sd=5", "--against", "own")
    assert (first["status"], first["against"]) == ("branch", None)
    second = arena.evaluate("beam", "mean=600 sd=5", "--against", "own")
    assert (second["status"], second["against"]) == ("branch", first["id"])
    assert arena.best() == "E0001"
    arena.evaluate("beam", "mean=1100 sd=5", "--against", "own")
    assert arena.best() == "E0001"
    # 同じソースでも、相手が違えば比べられる
    assert arena.evaluate("beam", "mean=1100 sd=5")["status"] == "promoted"


def test_cleanup_accepts_shorter_equal_code(arena: Arena) -> None:
    arena.evaluate("sa", "mean=1010 sd=0 padding=xxxxxxxxxxxxxxxxxxxx")
    assert arena.evaluate("sa", "mean=1010 sd=0", kind="cleanup")["status"] == "promoted"
    longer = arena.run(
        "eval", arena.write("sa", "mean=1010 sd=0 padding=xxxxxxxxxxxx"), "-w", "sa", "-k", "cleanup", "-m", "長い"
    )
    assert "短いソース" in longer.stderr


def test_lock_detects_tampering(arena: Arena) -> None:
    assert arena.run("lock").returncode == 0
    judge = arena.root / "harness" / "judge.py"
    judge.write_text(judge.read_text(encoding="utf-8") + "\n# 緩める\n", encoding="utf-8")
    done = arena.run("eval", arena.write("sa", "mean=1010 sd=5"), "-w", "sa", "-k", "param", "-m", "x")
    assert done.returncode == 2
    assert "harness/judge.py" in done.stderr


def test_lock_requires_division_and_baseline(tmp_path: Path) -> None:
    arena = Arena(tmp_path / "ahc999")
    assert "起点" in arena.run("lock").stderr
    settings = arena.root / "harness.toml"
    text = settings.read_text(encoding="utf-8")
    settings.write_text(text.replace('division_with_ai = "2026-01-01"', 'division_with_ai = ""'), encoding="utf-8")
    done = arena.run("eval", arena.write("base", "mean=1 sd=1"), "-w", "base", "-k", "structure", "-m", "x")
    assert "With AI 部門" in done.stderr


def test_practice_extends_only_finished_contests(arena: Arena) -> None:
    assert "終わったコンテストだけ" in arena.run("lock", "--practice", "8").stderr
    settings = arena.root / "harness.toml"
    text = settings.read_text(encoding="utf-8").replace("2099-01-01", "2026-01-02")
    settings.write_text(text.replace('division_with_ai = "2026-01-01"', 'division_with_ai = ""'), encoding="utf-8")
    assert "開催時間は終わっている" in arena.run("status").stdout
    assert arena.run("lock", "--practice", "8").returncode == 0
    assert "残り 0 日 7 時間" in arena.run("status").stdout


def test_forbidden_source_is_rejected(arena: Arena) -> None:
    source = arena.root / "workers" / "sa" / "main.rs"
    source.parent.mkdir(parents=True)
    source.write_text("// fake: mean=2000 sd=1\nuse std::thread;\nfn main() {}\n", encoding="utf-8")
    arena.run("eval", str(source), "-w", "sa", "-k", "speed", "-m", "並列化")
    assert "並列化" in arena.records()[-1]["reason"]


def test_worker_restarts_until_runs_are_done(arena: Arena) -> None:
    """担当の CLI が 1 件ずつで返ってきても、区切りの件数まで起動し直す。"""
    arena.run("lock")
    (arena.root / "workers" / "sa").mkdir(parents=True, exist_ok=True)
    (arena.root / "workers" / "sa" / "STRATEGY.md").write_text("方向", encoding="utf-8")
    fake = arena.tools / "codex"
    fake.write_text(
        f"#!/bin/sh\nn=$(ls registry/snapshots | wc -l | tr -d ' ')\n"
        f'printf "// fake: mean=1000 sd=5 v=$n\\nfn main() {{}}\\n" > workers/sa/main.rs\n'
        f'PYTHONPATH=. exec {sys.executable} -m harness.cli eval workers/sa/main.rs -w sa -k param -m "案 $n"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    done = arena.run("worker", "sa", "--cli", "codex", "--runs", "2")
    assert "区切りの 2 件に届いた" in done.stdout, done.stdout + done.stderr
    ran = [r for r in arena.records() if r["worker"] == "sa"]
    assert [r["agent"] for r in ran] == ["codex", "codex"]
    assert not list((arena.root / "work" / "workers").glob("*.pid"))


def test_status_and_writeup_use_ledger(arena: Arena) -> None:
    arena.evaluate("sa", "mean=1010 sd=5")
    arena.run("lb", "E0002", "123456", "--rank", "12")
    status = arena.run("status").stdout
    assert "E0002" in status
    assert "12 位" in status
    assert arena.run("writeup").returncode == 0
    report = (arena.root / "writeup.md").read_text(encoding="utf-8")
    assert "| E0002 | structure |" in report
    assert "123456" in report
