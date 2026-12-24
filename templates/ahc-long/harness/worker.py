"""担当をヘッドレスの CLI で動かし続ける。止まったら起動し直し、利用上限なら待つ。"""

import json
import os
import shutil
import signal
import subprocess
import time
from io import TextIOWrapper
from pathlib import Path

from harness.core import LOCK_FILE, ROOT, STOP_FILE, WORK, WORKERS, HarnessError, get_time, load_config, load_records
from harness.status import list_workers

# ログも採点の合図もこの時間増えなければ、固まったとみなして起動し直す
STALL_SEC = 30 * 60
POLL_SEC = 2

# この時間より短く、採点も通さずに終わったら、起動の失敗か利用上限とみなす
SHORT_ROUND_SEC = 120
FIRST_WAIT_SEC = 60
LONGEST_WAIT_SEC = 60 * 60
MAX_FAILURES = 12

# 採点を通さない回がこれだけ続いたら、方向を見直してもらう
MAX_EMPTY_ROUNDS = 3

# 採点は長いと 1 時間近くかかる。CLI がコマンドを途中で打ち切らないようにする
COMMAND_TIMEOUT_MS = 90 * 60 * 1000


def build_command(cli: str, prompt: str, last: Path, model: str | None) -> list[str]:
    chosen = ["--model", model] if model else []
    if cli == "claude":
        flags = ["--permission-mode", "auto", "--permission-prompts", "none"]
        return ["claude", "-p", prompt, *flags, "--output-format", "stream-json", "--verbose", *chosen]
    # 非対話では hook の確認画面が出ない。付けないと guard が動かない。動く hook は harness/hooks だけ
    flags = ["--approve-for-me", "--dangerously-bypass-hook-trust", "--skip-git-repo-check"]
    return ["codex", "exec", "-C", str(ROOT), *flags, "-o", str(last), *chosen, prompt]


def build_prompt(worker: str, runs: int, done: int, first: bool) -> str:
    text = (ROOT / "prompts" / "worker.md").read_text(encoding="utf-8").replace("{{WORKER}}", worker)
    text += f"\n\n## この回の区切り\n\n./ahc eval を {runs} 件通すまで続ける。いま {done} 件。"
    if not first:
        text += f"前の回の続きである。workers/{worker}/notes.md を読み、同じ案を繰り返さない。"
    return text


def count_runs(worker: str) -> int:
    return sum(r.worker == worker and r.status != "invalid" for r in load_records())


def run_worker(worker: str, cli: str, runs: int, model: str | None) -> None:
    strategy = WORKERS / worker / "STRATEGY.md"
    if not LOCK_FILE.exists():
        raise HarnessError("lock の前は担当を動かさない")
    if not strategy.exists():
        raise HarnessError(f"{strategy.relative_to(ROOT)} がない。workers/_template を写して、方向を書く")
    if worker in list_workers():
        raise HarnessError(f"{worker} は既に動いている")
    folder = WORK / "workers"
    folder.mkdir(parents=True, exist_ok=True)
    pid_file = folder / f"{worker}.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    keep_awake()
    try:
        loop_rounds(worker, cli, runs, model, folder)
    finally:
        pid_file.unlink(missing_ok=True)


def keep_awake() -> None:
    """担当が動いている間、Mac の自動スリープを止める。このプロセスが終われば一緒に終わる。"""
    if shutil.which("caffeinate"):
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], start_new_session=True)


def loop_rounds(worker: str, cli: str, runs: int, model: str | None, folder: Path) -> None:
    config = load_config()
    log, beat, last = (folder / f"{worker}.{name}" for name in ("log", "beat", "last.md"))
    env = {
        **os.environ,
        "AHC_AGENT": f"{cli}{f' ({model})' if model else ''}",
        "AHC_HEARTBEAT": str(beat),
        "AHC_SESSION": "1",
        "BASH_DEFAULT_TIMEOUT_MS": str(COMMAND_TIMEOUT_MS),
        "BASH_MAX_TIMEOUT_MS": str(COMMAND_TIMEOUT_MS),
        # Claude Code が利用上限の解除を自分で待つ。待たずに落ちたときは、下の待ち時間で受ける
        "CLAUDE_CODE_RETRY_WATCHDOG": "1",
    }
    before = count_runs(worker)
    failures = empty = 0
    first = True
    while (done := count_runs(worker) - before) < runs:
        if STOP_FILE.exists() or config.is_over():
            print(f"{worker}: {'STOP がある' if STOP_FILE.exists() else '開催時間が終わった'}ので止める（{done} 件）")
            return
        print(f"{worker}: {get_time()} 起動（{done}/{runs} 件）。ログは {log.relative_to(ROOT)}", flush=True)
        command = build_command(cli, build_prompt(worker, runs, done, first), last, model)
        started = time.monotonic()
        with log.open("a", encoding="utf-8") as out:
            out.write(f"\n===== {get_time()} {cli} =====\n")
            out.flush()
            watch_round(command, env, out, log, beat)
        first = False
        progressed = count_runs(worker) - before > done
        if progressed:
            failures = empty = 0
        elif time.monotonic() - started < SHORT_ROUND_SEC:
            failures += 1
            if failures > MAX_FAILURES:
                raise HarnessError(f"{cli} が {failures} 回続けてすぐに終わった。ログを読んで原因を直す: {log}")
            print(f"{worker}: ログの最後の行: {read_last_line(log)}", flush=True)
            wait_for_quota(worker, failures)
        else:
            empty += 1
            if empty >= MAX_EMPTY_ROUNDS:
                raise HarnessError(f"{worker} が {empty} 回続けて採点を通さなかった。方向を見直す: {last}")
    print(f"{worker}: 区切りの {runs} 件に届いた")


def read_last_line(log: Path) -> str:
    """すぐに終わった理由。利用上限・認証切れ・モデル名の誤りを、ログを開かずに見分けられるようにする。"""
    line = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1]
    try:
        data = json.loads(line)
    except ValueError:
        return line[:200]
    return str(data.get("result", line) if isinstance(data, dict) else line)[:200]


def watch_round(command: list[str], env: dict[str, str], out: TextIOWrapper, log: Path, beat: Path) -> None:
    """CLI を 1 回動かす。固まるか STOP が置かれたら、子プロセスごと止める。"""
    beat.touch()
    # 標準入力を閉じる。開いたままだと codex が入力を待ち続ける
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=out,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        while process.poll() is None:
            time.sleep(POLL_SEC)
            idle = time.time() - max(log.stat().st_mtime, beat.stat().st_mtime)
            if STOP_FILE.exists() or idle > STALL_SEC:
                if idle > STALL_SEC:
                    print(f"  {STALL_SEC // 60} 分間動きがないので起動し直す", flush=True)
                break
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def wait_for_quota(worker: str, failures: int) -> None:
    seconds = min(LONGEST_WAIT_SEC, FIRST_WAIT_SEC * 2 ** (failures - 1))
    print(f"{worker}: 利用上限か起動の失敗とみて {seconds // 60} 分待つ（{failures} 回目）", flush=True)
    until = time.monotonic() + seconds
    while time.monotonic() < until and not STOP_FILE.exists():
        time.sleep(POLL_SEC)
