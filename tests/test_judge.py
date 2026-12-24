"""採否の統計。しきい値を動かしたときに、誤採用が増えていないかを見張る。"""

import random

from harness.core import Rule
from harness.judge import decide, decide_simpler, estimate_chance, measure_diffs, summarize

RULE = Rule(z_keep=2.0, z_early=3.0, give_up=0.10)
LIMIT = 300
BLOCK = 6


def run_trial(rng: random.Random, effect: float) -> tuple[str, int]:
    """1 ケースの差が平均 effect、標準偏差 1 の候補を、本番と同じ手順で採点する。"""
    diffs: list[float] = []
    while True:
        diffs += [rng.gauss(effect, 1) for _ in range(BLOCK)]
        verdict = decide(summarize(diffs), LIMIT, RULE)
        if verdict:
            return verdict, len(diffs)


def test_useless_changes_are_rarely_kept() -> None:
    rng = random.Random(0)
    results = [run_trial(rng, 0.0) for _ in range(600)]
    kept = sum(v == "keep" for v, _ in results) / len(results)
    assert kept <= 0.05
    # 見込みのない候補は、上限まで回さずに打ち切る
    assert sum(n for _, n in results) / len(results) <= LIMIT * 0.5


def test_real_improvements_are_kept() -> None:
    rng = random.Random(0)
    # 上限まで回したときの標準誤差の 4 倍の改善
    results = [run_trial(rng, 4 / LIMIT**0.5) for _ in range(300)]
    assert sum(v == "keep" for v, _ in results) / len(results) >= 0.85


def test_diffs_are_positive_when_candidate_is_better() -> None:
    assert measure_diffs([100], [110], "max", "relative")[0] > 0
    assert measure_diffs([100], [90], "min", "relative")[0] > 0
    assert measure_diffs([100, 300], [100, 340], "max", "absolute") == [0, 20]
    assert measure_diffs([100, 300], [100, 260], "min", "absolute") == [0, 20]


def test_relative_scoring_weighs_cases_equally() -> None:
    small, large = measure_diffs([10, 1_000_000], [11, 1_100_000], "max", "relative")
    assert abs(small - large) < 1e-9


def test_one_collapsed_case_does_not_dominate() -> None:
    # 99 ケースで 2% 良く、1 ケースだけ 1000 倍悪い
    diffs = measure_diffs([100] * 100, [98] * 99 + [100_000], "min", "relative")
    assert min(diffs) >= -100
    assert summarize(diffs).delta > 0


def test_identical_scores_are_not_kept() -> None:
    assert measure_diffs([5, 7], [5, 7], "min", "relative") == [0, 0]
    summary = summarize([0.0] * LIMIT)
    assert (summary.z, summary.draw) == (0.0, LIMIT)
    assert decide(summary, LIMIT, RULE) == "drop"


def test_chance_grows_with_evidence() -> None:
    weak, strong = summarize([0.1, -0.1] * 50), summarize([0.3, -0.1] * 50)
    assert estimate_chance(weak, LIMIT, 2.0) < estimate_chance(strong, LIMIT, 2.0)


def test_simpler_code_is_kept_unless_worse() -> None:
    equal = summarize([0.1, -0.1] * (LIMIT // 2))
    worse = summarize([0.0, -0.2] * (LIMIT // 2))
    assert decide_simpler(equal, LIMIT) == "keep"
    assert decide_simpler(worse, LIMIT) == "drop"
