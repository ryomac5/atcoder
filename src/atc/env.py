"""置き場所と、手元の道具の在りか。"""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTESTS = ROOT / "contests"
TEMPLATES = ROOT / "templates"
# ./scripts/setup が作る、長期 AHC の依存のビルド済みの成果物
RUST_CACHE = ROOT / ".cache" / "rust"

# 名前はジャッジの言語に合わせる。短期 AHC と `atc test` で選ぶ
RUNTIMES = {
    "pypy": ROOT / "runtimes" / "pypy" / ".venv" / "bin" / "python",
    "cpython": ROOT / ".venv" / "bin" / "python",
}

# Homebrew の rustup は PATH に cargo を置かない
CARGO_DIRS = [Path("/opt/homebrew/opt/rustup/bin"), Path.home() / ".cargo" / "bin"]


class AtcError(Exception):
    """利用者に理由だけを見せて終わる失敗。"""


def find_runtime(name: str) -> Path:
    python = RUNTIMES[name]
    if not python.exists():
        raise AtcError(f"{name} の環境がない。リポジトリのルートで ./scripts/setup を実行する")
    return python


def find_cargo() -> Path:
    found = shutil.which("cargo")
    candidates = [Path(found)] if found else [d / "cargo" for d in CARGO_DIRS]
    for cargo in candidates:
        if cargo.exists():
            return cargo
    raise AtcError("cargo が見つからない。brew install rustup で導入する")


def find_pahcer() -> Path:
    found = shutil.which("pahcer")
    if not found:
        raise AtcError("pahcer が見つからない。cargo install pahcer --locked で導入する")
    return Path(found)


def count_fast_cores() -> int:
    """高性能コアの数。効率コアは遅く、時間で打ち切る解の点がケースごとに揺れるため、数に入れない。"""
    out = subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu"], capture_output=True, text=True, check=False)
    if out.returncode == 0 and out.stdout.strip().isdigit():
        return int(out.stdout)
    return max(1, (os.cpu_count() or 2) // 2)
