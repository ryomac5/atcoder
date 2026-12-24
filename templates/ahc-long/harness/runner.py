"""候補のビルド、入力の生成、pahcer での実行。"""

import json
import os
import re
import shutil
import signal
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

from harness.core import BIN, ROOT, WORK, Config, HarnessError, hash_file, touch_heartbeat

# pahcer には打ち切りがない。制限時間のこの倍を超えて戻らないケースは、止まらないものとして殺す
KILL_FACTOR = 4
KILL_MARGIN_SEC = 10
WARM_UP_SEC = 10

# ジャッジの提出の上限
MAX_SOURCE_BYTES = 512 * 1024

# 残しておく実行ファイルの数。消えても、写しのソースから作り直せる
KEPT_BINARIES = 30

# 提出できない、または採点をごまかせる書き方
FORBIDDEN = [
    (r"\bstd\s*::\s*(fs|net|process)\b", "ファイル・通信・外部プロセスはジャッジで使えない"),
    (r"\b(std\s*::\s*thread|rayon)\b", "並列化は手元の点だけを良くする。ジャッジのコア数に頼らない"),
    (r"\binclude(_str|_bytes)?\s*!", "提出は 1 ファイル。ほかのファイルは読めない"),
]


@dataclass(frozen=True)
class Case:
    seed: int
    score: int
    sec: float
    error: str

    @property
    def ok(self) -> bool:
        return self.score > 0


# ---- ソースとビルド ----


def check_source(source: Path) -> None:
    text = source.read_text(encoding="utf-8")
    size = len(text.encode())
    if size > MAX_SOURCE_BYTES:
        raise HarnessError(f"ソースが {size:,} バイトある。提出の上限は {MAX_SOURCE_BYTES:,} バイト")
    code = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.DOTALL)
    for pattern, reason in FORBIDDEN:
        found = re.search(pattern, code)
        if found:
            raise HarnessError(f"{found[0]} は使えない: {reason}")


def build(source: Path, config: Config) -> Path:
    """ジャッジと同じ設定でビルドする。同じソースなら前の実行ファイルを使う。"""
    binary = WORK / "bin" / f"{hash_file(source)[:16]}-{config.clock_scale:g}"
    if binary.exists():
        binary.touch()
        return binary
    project = WORK / "build"
    (project / "src").mkdir(parents=True, exist_ok=True)
    for name in ["Cargo.toml", "Cargo.lock"]:
        shutil.copyfile(ROOT / name, project / name)
    shutil.copyfile(source, project / "src" / "main.rs")
    env = {**os.environ, "AHC_CLOCK_SCALE": f"{config.clock_scale:g}", "CARGO_TARGET_DIR": str(WORK / "target")}
    command = ["cargo", "build", "--release", "--locked", "--offline", "--quiet"]
    done = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise HarnessError("コンパイルできない\n" + done.stderr[-4000:])
    binary.parent.mkdir(exist_ok=True)
    # 名前ごとに新しいファイルとして置く。同じ場所への上書きは、macOS が署名の不一致とみて実行を殺すことがある
    shutil.copy2(WORK / "target" / "release" / "main", binary)
    warm_up(binary)
    prune_binaries()
    return binary


def warm_up(binary: Path) -> None:
    """空の入力で 1 回だけ動かす。macOS は新しい実行ファイルの初回の起動で 2 秒ほど検査し、時間切れに見えるため。"""
    try:
        subprocess.run([str(binary)], stdin=subprocess.DEVNULL, capture_output=True, timeout=WARM_UP_SEC, check=False)
    except subprocess.TimeoutExpired:
        return  # 入力を待たずに動き続ける解答。検査は済んでいる


def prune_binaries() -> None:
    binaries = sorted((WORK / "bin").iterdir(), key=lambda p: p.stat().st_mtime)
    for old in binaries[:-KEPT_BINARIES]:
        old.unlink()


# ---- 入力 ----


def make_inputs(seeds: list[int], folder: Path) -> Path:
    """公式の gen で入力を作る。ファイル番号は seeds の並び順になる。"""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    (folder / "seeds.txt").write_text("".join(f"{seed}\n" for seed in seeds), encoding="utf-8")
    done = subprocess.run([str(BIN / "gen"), "seeds.txt"], cwd=folder, capture_output=True, text=True, check=False)
    made = len(list((folder / "in").glob("*.txt")))
    if done.returncode != 0 or made != len(seeds):
        raise HarnessError(f"gen が入力を {len(seeds)} 件作れなかった（{made} 件）\n{done.stderr[-2000:]}")
    return folder / "in"


# ---- 実行 ----


def write_settings(
    config: Config, binary: Path, inputs: Path, outputs: Path, start: int, end: int, threads: int
) -> Path:
    """pahcer_config.toml を雛形にして、この実行だけの設定を作る。走らせ方と点の読み方は雛形のまま使う。"""
    base = tomllib.loads((ROOT / "pahcer_config.toml").read_text(encoding="utf-8"))

    def swap(text: str) -> str:
        if text == "./main":
            return str(binary)
        if text in ("./vis", "./tester"):
            return str(BIN / text[2:])
        for name, folder in [("in", inputs), ("out", outputs / "out"), ("err", outputs / "err")]:
            text = text.replace(f"./tools/{name}/", f"{folder}/")
        return text

    lines = ["[general]", f"version = {json.dumps(base['general']['version'])}", "[problem]"]
    lines += [f"{key} = {json.dumps(value)}" for key, value in base["problem"].items()]
    lines += ["[test]", f"start_seed = {start}", f"end_seed = {end}", f"threads = {threads}"]
    lines += [f"out_dir = {json.dumps(str(outputs / 'pahcer'))}", "compile_steps = []"]
    for step in base["test"]["test_steps"]:
        lines.append("[[test.test_steps]]")
        for key, value in step.items():
            swapped = (
                [swap(v) for v in value]
                if isinstance(value, list)
                else swap(value)
                if isinstance(value, str)
                else value
            )
            lines.append(f"{key} = {json.dumps(swapped, ensure_ascii=False)}")
    outputs.mkdir(parents=True, exist_ok=True)
    path = outputs / "pahcer.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run_cases(
    config: Config, binary: Path, inputs: Path, outputs: Path, start: int, end: int, threads: int | None = None
) -> list[Case]:
    """[start, end) の入力を pahcer で走らせる。戻らないケースは error を付けて 0 点にする。"""
    threads = threads or config.threads
    settings = write_settings(config, binary, inputs, outputs, start, end, threads)
    command = ["pahcer", "run", "--setting-file", str(settings), "--json"]
    command += ["--no-compile", "--no-result-file", "--freeze-best-scores"]
    rounds = -(-(end - start) // threads)
    timeout = rounds * (config.time_limit_sec * KILL_FACTOR + KILL_MARGIN_SEC)
    touch_heartbeat()
    # vis は作業フォルダに vis.html を書くので、その置き場で動かす
    with subprocess.Popen(
        command, cwd=outputs, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    ) as process:
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            out, err = process.communicate()
    found = {}
    for line in out.splitlines():
        if line.startswith("{"):
            row = json.loads(line)
            found[row["seed"]] = Case(row["seed"], row["score"], row["execution_time"], row["error_message"])
    if not found and process.returncode not in (0, -signal.SIGKILL):
        raise HarnessError(f"pahcer が動かない\n{err[-2000:]}")
    lost = Case(-1, 0, timeout, "時間内に戻らなかった")
    return [found.get(seed, Case(seed, lost.score, lost.sec, lost.error)) for seed in range(start, end)]
