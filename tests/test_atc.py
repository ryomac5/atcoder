"""./atc の部品。ネットには出ない。"""

import json
import math
import subprocess
import sys
import zipfile
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from atc import ahc, algo
from atc.contest import AHC_LONG, AHC_SHORT, ALGO, build_contest
from atc.env import ROOT, AtcError
from atc.site import (
    ContestPage,
    convert_statement,
    count_official_cases,
    detect_scoring,
    find_tools_zip,
    parse_contest,
    parse_problems,
    parse_screens,
    read_session,
)

PRINT_PAGE = """
<div class="col-sm-12">
  <span class="h2">A - Advent Calendar</span>
  <p>実行時間制限: 2 sec / メモリ制限: 1024 MiB</p>
  <div id="task-statement"><span class="lang"><span class="lang-ja">
    <h3>問題文</h3><p><var>N</var> を出力せよ。</p>
    <h3>入力</h3><pre><var>N</var>
</pre>
    <h3>入力例 1</h3><pre>20 &lt;
</pre>
    <h3>出力例 1</h3><pre>4
</pre>
    <h3>入力例 2</h3><pre>
24
</pre>
    <h3>出力例 2</h3><pre>0
</pre>
  </span><span class="lang-en"><h3>Sample Input 1</h3><pre>99
</pre><h3>Sample Output 1</h3><pre>99
</pre></span></span></div>
</div>
<div class="col-sm-12">
  <span class="h2">B - Guess</span>
  <p>実行時間制限: 500 ms / メモリ制限: 1024 MiB</p>
  <div id="task-statement"><h3>入出力例</h3><p>なし</p><pre>1</pre></div>
</div>
"""


def make_page(hours: float, title: str = "AtCoder Heuristic Contest 999") -> ContestPage:
    start = datetime.fromisoformat("2026-12-26T15:00:00+09:00")
    return ContestPage(title, start, start + timedelta(hours=hours))


# ---- ページの解析 ----


def test_parse_problems_reads_samples_and_limits() -> None:
    first, second = parse_problems(PRINT_PAGE)
    assert (first.letter, first.title, first.limit_sec) == ("a", "Advent Calendar", 2.0)
    assert first.samples == [("20 <\n", "4\n"), ("24\n", "0\n")]
    assert (second.limit_sec, second.samples) == (0.5, [])


def test_parse_contest_and_screens() -> None:
    page = parse_contest(
        "<title>ABC 999 - AtCoder</title>"
        "<time class='fixtime fixtime-full'>2026-12-26 21:00:00+0900</time>"
        "<time class='fixtime fixtime-full'>2026-12-26 22:40:00+0900</time>"
    )
    assert (page.title, page.end - page.start) == ("ABC 999", timedelta(minutes=100))
    row = '<td class="text-center no-break"><a href="/contests/abc999/tasks/abc999_a">A</a></td>'
    assert parse_screens(row) == {"a": "abc999_a"}


def test_scoring_is_read_from_statement() -> None:
    # 目的が「小さくせよ」でも、得点が大きいほど良い問題がある（AHC070）
    short = "危険度をできるだけ小さくせよ。各テストケースの得点の合計が提出の得点となる。"
    long = "絶対スコアは小さければ小さいほど良い。相対評価スコアが得られ、その和が提出の得点となる。"
    assert detect_scoring(short) == ("max", "absolute")
    assert detect_scoring(long) == ("min", "relative")
    assert detect_scoring("得点の説明がない文") is None


def test_tools_zip_skips_windows_binary() -> None:
    page = 'href="https://img.atcoder.jp/ahc999/x_windows.zip" href="https://img.atcoder.jp/ahc999/x.zip"'
    assert find_tools_zip(page) == "https://img.atcoder.jp/ahc999/x.zip"


def test_statement_keeps_math_and_code() -> None:
    text = convert_statement("<h3>制約</h3><ul><li><var>N\\le 5</var></li></ul><pre>1 2\n</pre>")
    assert "## 制約" in text
    assert "- $N\\le 5$" in text
    assert "```\n1 2\n```" in text


def test_session_is_read_only_from_its_key(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    assert read_session(env) is None
    env.write_text("OTHER=1\nREVEL_SESSION='abc'\n", encoding="utf-8")
    assert read_session(env) == "abc"


# ---- コンテストの種類 ----


def test_kind_and_ai_policy_follow_contest_length() -> None:
    short, long = build_contest("ahc999", make_page(4)), build_contest("ahc999", make_page(240))
    algo_contest = build_contest("abc999", make_page(1.67, "AtCoder Beginner Contest 999"))
    assert (short.kind, short.ai) == (AHC_SHORT, "forbidden")
    assert (long.kind, long.ai) == (AHC_LONG, "allowed")
    assert (algo_contest.kind, algo_contest.ai) == (ALGO, "forbidden")


@pytest.mark.parametrize(
    ("expected", "actual", "same"),
    [
        ("1 2\n3\n", "1 2 3", True),
        ("0.5", "0.5000001", True),
        ("5", "5.0", False),
        ("1 2", "1", False),
        ("Yes", "No", False),
    ],
)
def test_match_output(expected: str, actual: str, same: bool) -> None:
    assert algo.match_output(expected, actual) is same


def test_waiting_message_appears_only_before_start() -> None:
    now = datetime.now().astimezone()
    later = build_contest("ahc999", ContestPage("AHC", now + timedelta(hours=1), now + timedelta(hours=5)))
    running = build_contest("ahc999", ContestPage("AHC", now - timedelta(hours=1), now + timedelta(hours=3)))
    assert "まだ始まっていない" in later.describe_wait()
    assert running.describe_wait() == ""


def test_submission_uses_the_right_source_and_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("atc.contest.CONTESTS", tmp_path)
    copied: list[bytes] = []
    opened: list[str] = []
    monkeypatch.setattr(algo.subprocess, "run", lambda command, **options: copied.append(options["input"]))
    monkeypatch.setattr(algo.webbrowser, "open", opened.append)
    monkeypatch.setattr(algo, "fetch_screens", lambda name: {"b": "abc998_x"})
    for contest, letter, path in [
        (build_contest("abc999", make_page(1.67, "AtCoder Beginner Contest 999")), "b", "b.py"),
        (build_contest("ahc999", make_page(4)), "a", "main.py"),
        (build_contest("ahc998", make_page(240)), "a", "src/main.rs"),
    ]:
        source = contest.directory / path
        source.parent.mkdir(parents=True)
        source.write_text(path, encoding="utf-8")
        algo.prepare_submission(contest, letter)
    assert copied == [b"b.py", b"main.py", b"src/main.rs"]
    assert [url.split("/contests/")[1] for url in opened] == [
        "abc999/submit?taskScreenName=abc998_x",
        "ahc999/submit?taskScreenName=ahc999_a",
        "ahc998/submit?taskScreenName=ahc998_a",
    ]


# ---- 公開しないもの ----


@pytest.mark.parametrize(
    "path",
    [
        "contests/abc999/a.py",
        "contests/ahc999/main.py",
        "contests/ahc998/src/main.rs",
        "contests/ahc998/submissions/1226-1500_E0001.rs",
        "main.py",
        "main.rs",
        "src/a.py",
        "main/a.py",
        "AHC/ahc999/main.py",
        ".env",
    ],
)
def test_solutions_and_cookie_are_ignored_by_git(path: str) -> None:
    """公開リポジトリなので、開催中の解答が 1 つでも入ると規則違反になる。"""
    assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", path], check=False).returncode == 0


# ---- 生成AIで作った雛形の扱い ----


def test_unpublished_template_is_not_placed_before_the_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """公開されていない雛形を、開催中のコンテストに置かない。"""
    monkeypatch.setattr("atc.contest.CONTESTS", tmp_path)
    now = datetime.now().astimezone()
    running = build_contest("ahc999", ContestPage("AHC", now - timedelta(hours=1), now + timedelta(hours=3)))
    over = build_contest("ahc998", ContestPage("AHC", now - timedelta(hours=9), now - timedelta(hours=5)))
    for contest in (running, over):
        contest.directory.mkdir()

    monkeypatch.setattr(ahc, "find_published_url", lambda contest, file: "")
    assert ahc.place_short_files(running, "sa")
    assert (running.directory / "main.py").read_text(encoding="utf-8") == ""
    assert ahc.place_short_files(over, "sa") == []
    assert "class State" in (over.directory / "main.py").read_text(encoding="utf-8")

    monkeypatch.setattr(ahc, "find_published_url", lambda contest, file: "https://example.com/x")
    assert ahc.place_short_files(running, "sa") == []
    first_line = (running.directory / "main.py").read_text(encoding="utf-8").splitlines()[0]
    assert first_line.endswith("https://example.com/x")


def test_template_url_requires_same_public_content(monkeypatch: pytest.MonkeyPatch) -> None:
    """URL を出すのは、手元と同じ中身が、開始前の日付で、誰にでも見えるときだけ。"""
    contest = build_contest("ahc999", make_page(4))
    template = ahc.SHORT_TEMPLATES / "sa.py"
    git = {"log": "abc123 2026-12-25T09:00:00+09:00", "remote": "https://github.com/someone/contests.git"}
    monkeypatch.setattr(ahc, "run_git", lambda *args: git[args[0]])
    public: dict[str, bytes] = {}
    monkeypatch.setattr(ahc, "fetch", public.get)
    raw = "https://raw.githubusercontent.com/someone/contests/abc123/templates/ahc-short/sa.py"

    assert ahc.find_published_url(contest, template) == ""  # 非公開か、まだ push していない
    public[raw] = b"old"
    assert ahc.find_published_url(contest, template) == ""  # 公開した後に手元を直した
    public[raw] = template.read_bytes()
    expected = "https://github.com/someone/contests/blob/abc123/templates/ahc-short/sa.py"
    assert ahc.find_published_url(contest, template) == expected
    git["remote"] = "git@github.com:someone/contests.git"
    assert ahc.find_published_url(contest, template) == expected

    git["log"] = "abc123 2026-12-26T16:00:00+09:00"
    assert ahc.find_published_url(contest, template) == ""  # 開始後の版
    git["log"], git["remote"] = "", ""
    assert ahc.find_published_url(contest, template) == ""  # commit も公開先もない


def test_tools_zip_is_found_in_downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cookie がないときは、利用者が落とした zip を使う。関係のない zip は選ばない。"""
    monkeypatch.setattr(ahc, "DOWNLOADS", tmp_path)
    with pytest.raises(AtcError, match="zip が見つからない"):
        ahc.locate_zip(None)
    for name, member in [("tools.zip", "tools/Cargo.toml"), ("photo.zip", "a.jpg")]:
        with zipfile.ZipFile(tmp_path / name, "w") as archive:
            archive.writestr(member, "")
    assert ahc.locate_zip(None) == (tmp_path / "tools.zip", True)


def fill_template(name: str, state: str, next_class: str) -> str:
    """雛形の State だけを、試験用の問題に置き換えたコード。"""
    text = (ahc.SHORT_TEMPLATES / f"{name}.py").read_text(encoding="utf-8")
    head, rest = text.split("class State:", 1)
    return head + state + "\n\n" + rest[rest.index(f"class {next_class}") :]


@pytest.mark.parametrize(("name", "sign"), [("sa", 1), ("sa_max", -1)])
def test_annealing_template_goes_the_right_way(name: str, sign: int) -> None:
    """x=30 が最良の 1 変数の問題。向きが逆なら端へ行く。"""
    state = f"""class State:
    def __init__(self): self.x = 90
    def value(self, x): return {sign} * (x - 30) ** 2
    def calc_score(self): return self.value(self.x)
    def calc_diff(self, move, budget): return self.value(move[0]) - self.value(self.x)
    def random_move(self, rng): return (min(100, max(0, self.x + rng.choice((-1, 1)))),)
    def apply(self, move): self.x = move[0]
    def kick(self, rng): self.x = rng.randrange(101)
    def copy_solution(self): return self.x
    def restore(self, solution): self.x = solution
    def write_output(self): print(self.x)
"""
    code = fill_template(name, state, "Solver").replace("TIME_LIMIT = 1.8", "TIME_LIMIT = 0.3")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "30"


@pytest.mark.parametrize(("work", "turns"), [(0, 50), (3000, 50), (20000, 100)])
def test_beam_template_keeps_the_time_limit(work: int, turns: int) -> None:
    """評価の重さが違っても時間を守り、時間が切れても手順を最後まで出す。"""
    state = f"""class State:
    def __init__(self): self.turns, self.total = {turns}, 0
    def copy(self):
        new = State.__new__(State)
        new.turns, new.total = self.turns, self.total
        return new
    def enumerate_moves(self): return [0, 1, 2]
    def calc_move_score(self, move):
        for _ in range({work}): pass
        return self.total + move
    def apply(self, move): self.total += move
    def key(self): return None
"""
    code = fill_template("beam", state, "Node").replace("TIME_LIMIT = 1.8", "TIME_LIMIT = 0.5")
    code += "\nprint(len(moves), sum(moves), time.perf_counter() - START)\n"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    count, total, seconds = done.stdout.split()
    assert (int(count), int(total)) == (turns, turns * 2)
    assert float(seconds) < 0.9


BROKEN_STATE = """class State:
    def __init__(self): self.x = [90]
    def calc_score(self): return (self.x[0] - 30) ** 2
    def calc_diff(self, move, budget): return (move[0] - 30) ** 2 - self.calc_score() + DIFF_ERROR
    def random_move(self, rng): return (self.x[0] + rng.choice((-1, 1)),)
    def apply(self, move): self.x[0] = move[0]
    def copy_solution(self): return COPY
    def restore(self, solution): self.x = RESTORE
    def write_output(self): print(self.x[0])
"""


@pytest.mark.parametrize(
    ("error", "copy", "restore", "message"),
    [
        ("0", "self.x[:]", "solution[:]", ""),
        ("1", "self.x[:]", "solution[:]", "calc_diff か apply"),
        ("0", "self.x", "solution[:]", "copy_solution か restore"),
        ("0", "self.x[:]", "solution", "copy_solution か restore"),
    ],
)
def test_check_mode_finds_broken_state(error: str, copy: str, restore: str, message: str) -> None:
    state = BROKEN_STATE.replace("DIFF_ERROR", error).replace("COPY", copy).replace("RESTORE", restore)
    code = fill_template("sa", state, "Solver").replace("TIME_LIMIT = 1.8", "TIME_LIMIT = 0.3")
    done = subprocess.run([sys.executable, "-c", code, "check"], capture_output=True, text=True, check=False)
    assert (done.returncode == 0) == (message == "")
    assert message in done.stderr


@pytest.mark.parametrize(("name", "start"), [("sa", "class Solver:"), ("beam", "class Node:")])
def test_example_uses_the_same_solver(name: str, start: str) -> None:
    """雛形の本体だけを直して、記入例が古いまま残るのを防ぐ。"""
    template, example = (
        (ahc.SHORT_TEMPLATES / path).read_text(encoding="utf-8").split(start)[1].split("\nmoves = ")[0]
        for path in (f"{name}.py", f"examples/{name}.py")
    )
    assert template == example


def test_examples_solve_their_problems() -> None:
    circle = [(round(500 + 400 * math.cos(k * 2.4)), round(500 + 400 * math.sin(k * 2.4))) for k in range(30)]
    cities = "\n".join(["30", *(f"{x} {y}" for x, y in circle)])
    order = [int(v) for v in run_example("sa", cities, "check").split()]
    assert sorted(order) == list(range(30))
    assert sum(math.dist(circle[order[i - 1]], circle[order[i]]) for i in range(30)) < 2 * math.pi * 400

    grid = "3 3 8\n0 1 1\n1 1 1\n1 1 1"  # 8 回で全部のマスを通れる
    y = x = 0
    seen = {(0, 0)}
    for move in run_example("beam", grid).strip():
        y, x = y + {"U": -1, "D": 1}.get(move, 0), x + {"L": -1, "R": 1}.get(move, 0)
        seen.add((y, x))
    assert seen == {(i, j) for i in range(3) for j in range(3)}


def run_example(name: str, text: str, *args: str) -> str:
    command = [sys.executable, str(ahc.SHORT_TEMPLATES / "examples" / f"{name}.py"), *args]
    return subprocess.run(command, input=text, capture_output=True, text=True, check=True).stdout


def test_pahcer_config_uses_judge_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("atc.contest.CONTESTS", tmp_path)
    contest = build_contest("ahc999", make_page(4))
    contest.directory.mkdir()
    ahc.write_pahcer_config(contest, "min", interactive=True, runtime="pypy", threads=4, cases=50)
    text = (contest.directory / "pahcer_config.toml").read_text(encoding="utf-8")
    python = json.dumps(str(ahc.find_runtime("pypy")))
    assert f'args = [{python}, "-X", "int_max_str_digits=0", "./main.py"]' in text
    assert 'objective = "Min"' in text
    assert "threads = 4" in text
    assert "end_seed = 50" in text
    assert '"cargo", "build"' in text


def test_written_answer_is_never_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("atc.contest.CONTESTS", tmp_path)
    contest = build_contest("ahc999", make_page(4))
    contest.directory.mkdir()
    (contest.directory / "main.py").write_text("print(1)\n", encoding="utf-8")
    ahc.place_short_files(contest, "sa")
    assert (contest.directory / "main.py").read_text(encoding="utf-8") == "print(1)\n"


def test_run_shows_score_scaled_to_official_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """手元の 2 ケースの合計を、順位表と見比べられる 150 ケース分に直す。"""
    assert count_official_cases("合計で 150 個のテストケースがあり、") == 150
    monkeypatch.setattr("atc.contest.CONTESTS", tmp_path)
    fake = tmp_path / "pahcer"
    result = {"total_score": 3000, "case_count": 2}
    fake.write_text(
        f"#!/bin/sh\nmkdir -p pahcer/json\necho \"引数 $*\"\necho '{json.dumps(result)}' > pahcer/json/result_1.json\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setattr(ahc, "find_pahcer", lambda: fake)
    contest = replace(build_contest("ahc999", make_page(4)), official_cases=150)
    contest.directory.mkdir()
    (contest.directory / "pahcer_config.toml").write_text("", encoding="utf-8")
    assert ahc.run_pahcer(contest, ["-c", "貪欲"]) == 0
    shown = capfd.readouterr().out
    assert "引数 run -c 貪欲" in shown
    assert "合計: 3,000 点（2 ケース）" in shown
    assert "本番の 150 ケースに換算: 225,000 点" in shown
