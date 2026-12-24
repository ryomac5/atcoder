"""コンテスト 1 件の情報。contest.json に置き、AI の使用を止める hook もこれを読む。"""

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from atc.env import CONTESTS, AtcError
from atc.site import ContestPage

ALGO = "algo"
AHC_SHORT = "ahc-short"
AHC_LONG = "ahc-long"

# 短期は 4〜6 時間、長期は 10 日ほど。1 日を境に見分ける
LONG_CONTEST = timedelta(days=1)

INFO_FILE = "contest.json"


@dataclass(frozen=True)
class Contest:
    name: str
    kind: str
    title: str
    start: str
    end: str
    # 開催中の生成AI。forbidden なら hook が止める。終了後はどちらでも使える
    ai: str
    # 順位表の点に使われるケース数。得点の和で競う AHC だけで使う
    official_cases: int = 0

    @property
    def directory(self) -> Path:
        return CONTESTS / self.name

    def describe_wait(self) -> str:
        """まだ始まっていなければ、その案内。始まっていれば空。"""
        start = datetime.fromisoformat(self.start)
        if datetime.now().astimezone() >= start:
            return ""
        return f"まだ始まっていない（{start:%m/%d %H:%M} から）。始まったら同じコマンドをもう一度実行する"

    def is_over(self, now: datetime | None = None) -> bool:
        return (now or datetime.now().astimezone()) >= datetime.fromisoformat(self.end)


def check_name(name: str) -> str:
    lowered = name.lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", lowered):
        raise AtcError(f"コンテスト名の形が違う: {name}（例: abc490, ahc076）")
    return lowered


def build_contest(name: str, page: ContestPage, is_long: bool | None = None) -> Contest:
    """部門の種類を、名前と開催時間から決める。"""
    if not (name.startswith(("ahc", "masters", "awtf")) or "heuristic" in page.title.lower()):
        kind = ALGO
    elif is_long if is_long is not None else page.end - page.start >= LONG_CONTEST:
        kind = AHC_LONG
    else:
        kind = AHC_SHORT
    # 長期は With AI 部門で出る前提。Human Only 部門で出るなら contest.json の ai を forbidden に直す
    ai = "allowed" if kind == AHC_LONG else "forbidden"
    return Contest(name, kind, page.title, page.start.isoformat(), page.end.isoformat(), ai)


def save_contest(contest: Contest) -> None:
    contest.directory.mkdir(parents=True, exist_ok=True)
    text = json.dumps(asdict(contest), ensure_ascii=False, indent=2)
    (contest.directory / INFO_FILE).write_text(text + "\n", encoding="utf-8")


def load_contest(directory: Path) -> Contest:
    return Contest(**json.loads((directory / INFO_FILE).read_text(encoding="utf-8")))


def find_contest(name: str | None, cwd: Path) -> Contest:
    """名前がなければ、いまいるフォルダのコンテスト。外にいれば、最後に作ったコンテスト。"""
    if name:
        directory = CONTESTS / check_name(name)
        if not (directory / INFO_FILE).exists():
            raise AtcError(f"contests/{directory.name} がない。先に ./atc new {directory.name} を実行する")
        return load_contest(directory)
    for parent in [cwd, *cwd.parents]:
        if parent.parent == CONTESTS and (parent / INFO_FILE).exists():
            return load_contest(parent)
    made = sorted(CONTESTS.glob(f"*/{INFO_FILE}"), key=lambda p: p.stat().st_mtime)
    if not made:
        raise AtcError("コンテストがまだない。先に ./atc new <コンテスト名> を実行する")
    return load_contest(made[-1].parent)
