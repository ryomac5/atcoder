"""採否の統計。同じ入力での差だけを見る。ファイルにも計算機にも触らない。"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist, fmean, stdev

from harness.core import Rule

# これより少ないケースでは、打ち切りも採用も決めない
MIN_TO_DROP = 24
MIN_TO_KEEP = 60

# 途中の見込みを出すとき、いまの差をこの分だけ良い方に見る。序盤の揺れで良い案を捨てないため
OPTIMISM = 1.0

# cleanup の線。短くなったコードは、悪化の兆しがなければ採る。
# 性能の同じ整理を 84% の割合で採る。悪化を見逃しても、損は標準誤差の範囲に収まる
SIMPLER_OK = -1.0
SIMPLER_DROP = -2.0


@dataclass(frozen=True)
class Summary:
    n: int
    delta: float
    se: float
    z: float
    win: int
    draw: int
    lose: int

    def __str__(self) -> str:
        return (
            f"Δ={self.delta:+.4f}% ± {self.se:.4f} (z={self.z:+.2f}) "
            f"{self.n} ケース 勝{self.win} 分{self.draw} 敗{self.lose}"
        )


def measure_diffs(base: Sequence[float], cand: Sequence[float], objective: str, scoring: str) -> list[float]:
    """ケースごとの差を % で返す。正なら候補が良い。

    absolute は得点の和で順位が決まるので、差を基準の平均で割る。点の大きいケースほど重い。
    relative はケースごとに競うので、良い方を 1 とした相対スコアの差にする。どのケースも同じ重さになり、
    ±100% に収まるので、1 ケースの大崩れが全体の判断を支配しない。
    """
    sign = 1 if objective == "max" else -1
    if scoring == "relative":
        return [
            math.copysign(100 * (1 - min(b, c) / max(b, c)), sign * (c - b)) for b, c in zip(base, cand, strict=True)
        ]
    scale = 100 / fmean(base)
    return [sign * scale * (c - b) for b, c in zip(base, cand, strict=True)]


def summarize(diffs: list[float]) -> Summary:
    n = len(diffs)
    delta = fmean(diffs)
    spread = stdev(diffs) if n > 1 else 0.0
    se = spread / math.sqrt(n)
    # 全ケースで同じ差なら揺れがない。差の向きだけで決まる
    z = delta / se if se > 0 else math.copysign(math.inf, delta) if delta else 0.0
    win, lose = sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)
    return Summary(n, delta, se, z, win, n - win - lose, lose)


def estimate_chance(summary: Summary, limit: int, z_keep: float) -> float:
    """上限まで回したときに、採用の線へ届く見込み。"""
    share = summary.n / limit
    if share >= 1:
        return float(summary.z >= z_keep)
    expected = (summary.z + OPTIMISM) / math.sqrt(share)
    return NormalDist().cdf((expected - z_keep) / math.sqrt(1 - share))


def decide(summary: Summary, limit: int, rule: Rule) -> str | None:
    """keep か drop。まだ決められないなら None。"""
    if summary.n >= limit:
        return "keep" if summary.z >= rule.z_keep else "drop"
    if summary.n >= MIN_TO_KEEP and summary.z >= rule.z_early:
        return "keep"
    if summary.n >= MIN_TO_DROP and estimate_chance(summary, limit, rule.z_keep) < rule.give_up:
        return "drop"
    return None


def decide_simpler(summary: Summary, limit: int) -> str | None:
    """コードを短くした候補の採否。良くなる必要はなく、悪化の兆しがなければよい。"""
    if summary.n >= limit:
        return "keep" if summary.z >= SIMPLER_OK else "drop"
    if summary.n >= limit / 2 and summary.z >= 1:
        return "keep"
    if summary.n >= MIN_TO_KEEP and summary.z <= SIMPLER_DROP:
        return "drop"
    return None
