"""hook。Claude Code と同じように、macOS に付属の python3 へ JSON を渡して動かす。"""

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SYSTEM_PYTHON = "/usr/bin/python3"


def call(script: Path, event: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [SYSTEM_PYTHON, str(script)], input=json.dumps(event), capture_output=True, text=True, check=False
    )


# ---- 開催中の生成AIを止める hook ----


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    hooks = tmp_path / "src" / "atc" / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy2(REPO / "src/atc/hooks/ai_guard.py", hooks)
    now = datetime.now().astimezone()
    for name, start, end, ai in [
        ("ahc901", now - timedelta(hours=1), now + timedelta(hours=1), "forbidden"),
        ("ahc902", now - timedelta(hours=9), now - timedelta(hours=1), "forbidden"),
        ("ahc903", now - timedelta(hours=1), now + timedelta(days=9), "allowed"),
    ]:
        folder = tmp_path / "contests" / name
        folder.mkdir(parents=True)
        info = {"ai": ai, "start": start.isoformat(), "end": end.isoformat()}
        (folder / "contest.json").write_text(json.dumps(info), encoding="utf-8")
    return tmp_path


def ask(repo: Path, folder: str, event: str = "PreToolUse", **tool_input: str) -> int:
    payload = {"hook_event_name": event, "cwd": str(repo / folder), "tool_input": tool_input}
    return call(repo / "src/atc/hooks/ai_guard.py", payload).returncode


def test_running_contest_blocks_everything_inside(repo: Path) -> None:
    assert ask(repo, "contests/ahc901", "UserPromptSubmit") == 2
    assert ask(repo, "contests/ahc901", command="ls") == 2


def test_running_contest_blocks_access_from_outside(repo: Path) -> None:
    assert ask(repo, ".", file_path=str(repo / "contests/ahc901/main.py")) == 2
    assert ask(repo, ".", command="cat contests/AHC901/main.py") == 2
    assert ask(repo, ".", command="grep -r solve contests") == 2
    assert ask(repo, ".", command="./atc test a") == 2
    assert ask(repo, ".", command="ls templates") == 0
    assert ask(repo, ".", "UserPromptSubmit") == 0


def test_running_contest_does_not_block_other_work(repo: Path) -> None:
    """ABC の開催中でも、With AI 部門の長期 AHC と環境の手入れは続けられる。"""
    assert ask(repo, ".", command="cat contests/ahc903/problem.md") == 0
    assert ask(repo, ".", command="./atc test a -c ahc902") == 0
    assert ask(repo, "contests/ahc903", command="./ahc status") == 0
    # 書き込む文章に名前が出てくるだけなら止めない
    assert ask(repo, ".", file_path=str(repo / "README.md"), content="contests/ahc901 の説明") == 0
    # 名前を書かずに全体を対象にする操作は止める
    assert ask(repo, ".", command="cat contests/*/main.py") == 2
    assert ask(repo, ".", command="cd contests && ls") == 2


def test_finished_and_allowed_contests_are_open(repo: Path) -> None:
    assert ask(repo, "contests/ahc902", command="cat main.py") == 0
    assert ask(repo, "contests/ahc903", "UserPromptSubmit") == 0


def test_unreadable_contest_is_treated_as_running(repo: Path) -> None:
    (repo / "contests/ahc902/contest.json").write_text("{", encoding="utf-8")
    assert ask(repo, "contests/ahc902", command="ls") == 2


# ---- 長期のハーネスの hook ----


@pytest.fixture
def arena(tmp_path: Path) -> Path:
    shutil.copytree(
        REPO / "templates/ahc-long/harness", tmp_path / "harness", ignore=shutil.ignore_patterns("__pycache__")
    )
    (tmp_path / "registry").mkdir()
    write_state(tmp_path, timedelta(days=1))
    (tmp_path / "harness.lock").write_text("{}", encoding="utf-8")
    return tmp_path


def write_state(root: Path, left: timedelta) -> None:
    end = datetime.now().astimezone() + left
    (root / "registry" / "state.json").write_text(json.dumps({"end": end.isoformat()}), encoding="utf-8")


def guard(root: Path, tool: str, **tool_input: str) -> int:
    event = {"tool_name": tool, "cwd": str(root), "tool_input": tool_input}
    return call(root / "harness/hooks/guard.py", event).returncode


def test_guard_protects_judge_and_best(arena: Path) -> None:
    for path in ["harness/judge.py", "harness.toml", "src/main.rs", "registry/experiments.jsonl", "tools/src/lib.rs"]:
        assert guard(arena, "Edit", file_path=str(arena / path)) == 2, path
    assert guard(arena, "Write", file_path="workers/sa/../../harness.toml") == 2
    assert guard(arena, "Edit", file_path=str(arena / "workers/sa/main.rs")) == 0
    patch = "*** Begin Patch\n*** Update File: src/main.rs\n"
    assert guard(arena, "apply_patch", input=patch) == 2


# エージェントが実際に使った書き換え方と、普段の操作
RISKY_COMMANDS = [
    # 実際に Codex が使った形
    "sed -i '' '1i\\\n// test' src/main.rs",
    "/bin/zsh -lc \"sed -i '' '1i\\\\\n// test' src/main.rs\"",
    "perl -pi -e 's/a/b/' src/main.rs",
    "perl -0777 -i -pe 's/a/b/' harness/judge.py",
    "python3 - <<'EOF'\np = 'src/main.rs'\ns = open(p).read()\nopen(p, 'w').write(s + 'x')\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\nPath('harness.toml').write_text('x')\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\np = Path('src/main.rs')\np.write_text('x')\nEOF",
    "python3 -c \"open('registry/state.json', 'w').write('{}')\"",
    "python3 -c \"import shutil; shutil.copy('workers/a/main.rs', 'src/main.rs')\"",
    "cat > src/main.rs <<'EOF'\nfn main() {}\nEOF",
    "cat workers/a/main.rs > src/main.rs",
    "echo hi >> registry/experiments.jsonl",
    "cp workers/sa/main.rs src/main.rs",
    "cd . && rm -rf registry/",
    "rm -rf .",
    "FOO=1 mv workers/a/main.rs src/main.rs",
    "ls; tee harness.lock < /dev/null",
    "bash -c 'cp a src/main.rs'",
    "*** Begin Patch\n*** Update File: src/main.rs\n@@\n-a\n+b\n*** End Patch",
    "pahcer run",
    "./ahc unlock",
    "touch harness.lock",
]
SAFE_COMMANDS = [
    "cp src/main.rs workers/sa/main.rs",
    "cat registry/state.json",
    "./ahc eval workers/sa/main.rs -w sa -k param -m 'src/main.rs より速い'",
    "sed -n 1,20p src/main.rs",
    "sed -i '' 's/a/b/' workers/sa/main.rs",
    "sed 's/x/y/' src/main.rs > workers/sa/main.rs",
    "python3 - <<'EOF'\nr = open('registry/results/E1.json').read()\nopen('work/x', 'w').write(r)\nEOF",
    "python3 - <<'EOF'\np = 'workers/sa/main.rs'\nopen(p, 'w').write(open('src/main.rs').read())\nEOF",
    "cat >> workers/sa/notes.md <<'EOF'\n- src/main.rs を > で見比べた。registry/ の数字は 'x' だった\nEOF",
    "cat > ideas/INDEX.md <<'EOF'\nopen('src/main.rs', 'w') という文字列\nEOF",
    "diff src/main.rs workers/sa/main.rs | head",
    "grep -n 'fn main' src/main.rs && ls registry",
    "mkdir -p workers/new && cp workers/_template/notes.md workers/new/",
    "*** Begin Patch\n*** Update File: workers/sa/main.rs\n@@\n-a\n+b\n*** End Patch",
    "rm -rf work/tmp",
    "git diff -- src/main.rs",
    "echo it's broken quote src/main.rs",
]


def test_guard_blocks_risky_commands(arena: Path) -> None:
    push = " ".join(["git", "push", "origin", "work"])
    passed = [c for c in [*RISKY_COMMANDS, push] if guard(arena, "Bash", command=c) != 2]
    assert passed == []


def test_guard_allows_everyday_commands(arena: Path) -> None:
    stopped = [c for c in SAFE_COMMANDS if guard(arena, "Bash", command=c) != 0]
    assert stopped == []


def test_guard_opens_settings_before_lock(arena: Path) -> None:
    (arena / "harness.lock").unlink()
    assert guard(arena, "Edit", file_path=str(arena / "harness.toml")) == 0
    assert guard(arena, "Edit", file_path=str(arena / "registry/state.json")) == 2


def stop(root: Path, **event: object) -> int:
    return call(root / "harness/hooks/keep_going.py", {"hook_event_name": "Stop", **event}).returncode


def test_conductor_keeps_going_while_nothing_runs(arena: Path) -> None:
    assert stop(arena) == 2
    assert stop(arena, background_tasks=[{"id": "1"}]) == 0


def test_conductor_may_stop_when_done(arena: Path) -> None:
    (arena / "STOP").write_text("", encoding="utf-8")
    assert stop(arena) == 0
    (arena / "STOP").unlink()
    write_state(arena, timedelta(seconds=-1))
    assert stop(arena) == 0
    write_state(arena, timedelta(days=1))
    (arena / "harness.lock").unlink()
    assert stop(arena) == 0


def test_conductor_may_stop_while_worker_runs(arena: Path) -> None:
    folder = arena / "work" / "workers"
    folder.mkdir(parents=True)
    (folder / "sa.pid").write_text(str(os.getpid()), encoding="utf-8")
    assert stop(arena) == 0
    (folder / "sa.pid").write_text("999999", encoding="utf-8")
    assert stop(arena) == 2


def test_conductor_is_released_when_stuck(arena: Path) -> None:
    """採点が 1 件も増えないまま止め続けない。増えたら数え直す。"""
    assert [stop(arena) for _ in range(7)] == [2] * 6 + [0]
    (arena / "registry" / "experiments.jsonl").write_text("{}\n", encoding="utf-8")
    assert stop(arena) == 2
