"""ABC・ARC・AGC の用意、サンプルでの確認、提出の準備。"""

import math
import subprocess
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from atc.contest import AHC_LONG, AHC_SHORT, Contest
from atc.env import TEMPLATES, AtcError, find_runtime
from atc.site import BASE, LOGIN_HINT, fetch_problems, fetch_screens

# AHC は 1 問だけなので、解答の場所が記号で変わらない
AHC_SOURCES = {AHC_SHORT: "main.py", AHC_LONG: "src/main.rs"}

# ログインしていないなどで問題の数が分からないときに作る分
DEFAULT_LETTERS = "abcdefg"
# 手元の計測には起動時間が混ざるので、打ち切りは制限時間より長くする
KILL_FACTOR = 3
FLOAT_TOLERANCE = 1e-6


@dataclass(frozen=True)
class Verdict:
    status: str
    sec: float
    output: str
    error: str


# ---- 用意 ----


def set_up_contest(contest: Contest) -> list[str]:
    """問題ごとの解答ファイルとサンプルを置く。書きかけの解答は上書きしない。"""
    problems = fetch_problems(contest.name)
    letters = [p.letter for p in problems] or list(DEFAULT_LETTERS)
    template = (TEMPLATES / "algo" / "main.py").read_text(encoding="utf-8")
    for letter in letters:
        source = contest.directory / f"{letter}.py"
        if not source.exists():
            source.write_text(template, encoding="utf-8")
    for problem in problems:
        tests = contest.directory / "tests" / problem.letter
        tests.mkdir(parents=True, exist_ok=True)
        (tests / "limit").write_text(f"{problem.limit_sec}\n", encoding="utf-8")
        for i, (given, expected) in enumerate(problem.samples, 1):
            (tests / f"{i}.in").write_text(given, encoding="utf-8")
            (tests / f"{i}.out").write_text(expected, encoding="utf-8")
    if not problems:
        return [
            contest.describe_wait() or f"サンプルを取れなかった。{LOGIN_HINT}。書いたら同じコマンドをもう一度実行する"
        ]
    lacking = [p.letter for p in problems if not p.samples]
    return [f"サンプルを読めなかった問題: {', '.join(lacking)}"] if lacking else []


# ---- 確認 ----


def match_output(expected: str, actual: str) -> bool:
    """空白の違いを無視して比べる。小数は誤差を許す。"""
    left, right = expected.split(), actual.split()
    return len(left) == len(right) and all(match_token(a, b) for a, b in zip(left, right, strict=True))


def match_token(expected: str, actual: str) -> bool:
    if expected == actual:
        return True
    # 整数どうしの違いを誤差で通さないよう、期待値が小数のときだけ数値で比べる
    if "." not in expected:
        return False
    try:
        a, b = float(expected), float(actual)
    except ValueError:
        return False
    return math.isclose(a, b, rel_tol=FLOAT_TOLERANCE, abs_tol=FLOAT_TOLERANCE)


def run_sample(python: Path, source: Path, given: str, expected: str, limit_sec: float) -> Verdict:
    command = [str(python), "-X", "int_max_str_digits=0", str(source)]
    start = time.perf_counter()
    try:
        done = subprocess.run(
            command, input=given, capture_output=True, text=True, timeout=limit_sec * KILL_FACTOR, check=False
        )
    except subprocess.TimeoutExpired:
        return Verdict("TLE", limit_sec * KILL_FACTOR, "", "")
    sec = time.perf_counter() - start
    if done.returncode != 0:
        return Verdict("RE", sec, done.stdout, done.stderr)
    if not match_output(expected, done.stdout):
        return Verdict("WA", sec, done.stdout, done.stderr)
    return Verdict("TLE" if sec > limit_sec else "AC", sec, done.stdout, done.stderr)


def check_samples(contest: Contest, letter: str, runtime: str) -> bool:
    source = find_source(contest, letter)
    tests = contest.directory / "tests" / letter
    cases = sorted(tests.glob("*.in"), key=lambda p: (len(p.stem), p.stem))
    if not cases:
        raise AtcError(f"{contest.name} の {letter} のサンプルがない。{LOGIN_HINT}")
    limit = tests / "limit"
    limit_sec = float(limit.read_text(encoding="utf-8")) if limit.exists() else 2.0
    python = find_runtime(runtime)
    passed = 0
    for case in cases:
        given = case.read_text(encoding="utf-8")
        expected = case.with_suffix(".out").read_text(encoding="utf-8")
        verdict = run_sample(python, source, given, expected, limit_sec)
        passed += verdict.status == "AC"
        print(f"{verdict.status:<3} {case.stem:>3}  {verdict.sec * 1000:6.0f} ms")
        if verdict.status != "AC":
            print_failure(given, expected, verdict)
    print(f"{passed} / {len(cases)} 件が正解（{runtime}, 制限 {limit_sec:g} 秒）")
    return passed == len(cases)


def print_failure(given: str, expected: str, verdict: Verdict) -> None:
    for title, text in [
        ("入力", given),
        ("期待する出力", expected),
        ("実際の出力", verdict.output),
        ("標準エラー", verdict.error),
    ]:
        if text.strip():
            print(f"  --- {title}")
            print("\n".join(f"  {line}" for line in text.rstrip().splitlines()[:30]))


def find_source(contest: Contest, letter: str) -> Path:
    source = contest.directory / AHC_SOURCES.get(contest.kind, f"{letter}.py")
    if not source.exists():
        raise AtcError(f"{source} がない")
    return source


# ---- 提出 ----


def prepare_submission(contest: Contest, letter: str) -> str:
    """解答をクリップボードに写し、提出ページを開く。送信は利用者が行う。"""
    source = find_source(contest, letter)
    subprocess.run(["pbcopy"], input=source.read_bytes(), check=True)
    screen = fetch_screens(contest.name).get(letter, f"{contest.name}_{letter}")
    url = f"{BASE}/contests/{contest.name}/submit?taskScreenName={screen}"
    webbrowser.open(url)
    return url
