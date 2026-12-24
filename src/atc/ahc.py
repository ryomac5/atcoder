"""AHC の用意。短期も長期も、公式ツールを展開して pahcer で採点できる所まで同じ手順で作る。"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from atc.contest import AHC_LONG, Contest, save_contest
from atc.env import ROOT, RUST_CACHE, TEMPLATES, AtcError, count_fast_cores, find_cargo, find_pahcer, find_runtime
from atc.site import LOGIN_HINT, Problem, count_official_cases, detect_scoring, fetch, fetch_problems, open_url

DOWNLOADS = Path.home() / "Downloads"
SHORT_TEMPLATES = TEMPLATES / "ahc-short"

SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

# 長期は、採点の間もエージェントがビルドや分析をする。その分の高性能コアを 1 つ空ける
CORES_FOR_AGENT = 1


def set_up_contest(
    contest: Contest, zip_arg: str | None, objective: str | None, cases: int, runtime: str, template: str
) -> list[str]:
    """公式ツールを展開し、pahcer の設定と解答の土台を置く。戻り値は利用者に伝えること。"""
    directory = contest.directory
    # 長期の台帳があるのに展開し直すと、最良の版とハーネスが食い違う
    if (directory / "pahcer_config.toml").exists() or (directory / "registry").exists():
        raise AtcError(f"{directory} は用意済み。作り直すなら、中身を確かめてからフォルダを移す")
    problem = next(iter(fetch_problems(contest.name)), None)

    zip_path = None
    # 途中で失敗したときのやり直しと、利用者が手で展開したときは、いまの tools をそのまま使う
    if not (directory / "tools" / "Cargo.toml").exists():
        zip_path, disposable = locate_zip(zip_arg or (problem.tools_zip if problem else None))
        print(f"公式ツール: {zip_path}")
        extract_tools(zip_path, directory)
        zip_path = zip_path if disposable else None
    interactive = (directory / "tools" / "src" / "bin" / "tester.rs").exists()
    build_tools(directory, "tester" if interactive else "vis")
    count = ensure_inputs(directory / "tools", cases)

    detected = detect_scoring(problem.statement) if problem else None
    if problem and detected and detected[1] == "absolute":
        save_contest(replace(contest, official_cases=count_official_cases(problem.statement)))
    chosen = objective or (detected[0] if detected else "max")
    is_long = contest.kind == AHC_LONG
    threads = max(1, count_fast_cores() - (CORES_FOR_AGENT if is_long else 0))
    write_pahcer_config(contest, chosen, interactive, runtime, threads, count)
    kind = "インタラクティブ" if interactive else "非インタラクティブ"
    notes = [f"{kind}、{'最大化' if chosen == 'max' else '最小化'}、{count} ケース、同時 {threads} 本"]
    if not (objective or detected):
        notes.append("得点の向きを読み取れず、最大化にした。最小化なら pahcer_config.toml の objective を Min に直す")
    if is_long:
        place_long_files(contest, problem, chosen, detected[1] if detected else "", interactive, threads)
    else:
        notes += place_short_files(contest, template)
    if zip_path:
        zip_path.unlink()
    return notes


# ---- 公式ツール ----


def locate_zip(source: str | None) -> tuple[Path, bool]:
    """zip の場所と、展開した後に消してよいか。source はパスか URL。"""
    if source and source.startswith("https://"):
        return download_zip(source), True
    if source:
        path = Path(source).expanduser()
        if not path.is_file():
            raise AtcError(f"zip がない: {path}")
        return path, False
    # 利用者がブラウザで落としたもの。用が済んだ zip を Downloads に残さない
    for path in sorted(DOWNLOADS.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
        if has_tools(path):
            return path, True
    raise AtcError(
        f"公式ツールの zip が見つからない。問題ページの zip を ~/Downloads に置くか、URL を渡す。{LOGIN_HINT}"
    )


def download_zip(url: str) -> Path:
    handle, name = tempfile.mkstemp(suffix=".zip")
    with os.fdopen(handle, "wb") as file:
        file.write(open_url(url))
    return Path(name)


def has_tools(path: Path) -> bool:
    if not zipfile.is_zipfile(path):
        return False
    with zipfile.ZipFile(path) as archive:
        return "tools/Cargo.toml" in archive.namelist()


def extract_tools(zip_path: Path, directory: Path) -> None:
    """tools/ だけを取り出す。macOS が混ぜる余計なファイルは捨てる。"""
    if not has_tools(zip_path):
        raise AtcError(f"{zip_path} に tools/Cargo.toml がない。公式ローカルツール（Rust のソース）の zip を渡す")
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.namelist():
            if member.startswith("tools/") and not Path(member).name.startswith("._"):
                archive.extract(member, directory)


def run_cargo(args: list[str], cwd: Path) -> None:
    cargo = find_cargo()
    # rustup の cargo は、隣にある rustc を PATH から探す
    env = {**os.environ, "PATH": f"{cargo.parent}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run([str(cargo), *args], cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise AtcError(f"cargo {' '.join(args)} が失敗した（{cwd}）\n{done.stderr[-3000:]}")


def build_tools(directory: Path, scorer: str) -> None:
    print("公式ツールをビルドしている")
    run_cargo(["build", "--release"], directory / "tools")
    built = directory / "tools" / "target" / "release" / scorer
    if not built.exists():
        raise AtcError(f"採点に使う {scorer} が tools にない。tools/src/bin を見て pahcer_config.toml を手で書く")
    shutil.copy2(built, directory / scorer)


def ensure_inputs(tools: Path, cases: int) -> int:
    """入力が足りなければ、公式の gen で seed 0 から作る。"""
    count = len(list((tools / "in").glob("*.txt")))
    if count < cases:
        seeds = tools / f"seeds_{cases}.txt"
        seeds.write_text("".join(f"{seed}\n" for seed in range(cases)), encoding="utf-8")
        subprocess.run([str(tools / "target" / "release" / "gen"), seeds.name], cwd=tools, check=True)
        count = len(list((tools / "in").glob("*.txt")))
    return count


# ---- pahcer ----


def write_pahcer_config(
    contest: Contest, objective: str, interactive: bool, runtime: str, threads: int, cases: int
) -> None:
    """pahcer init の出力を、この環境の道具とジャッジの実行方法に合わせて直す。"""
    is_long = contest.kind == AHC_LONG
    config = contest.directory / "pahcer_config.toml"
    # Rust では、この名前がそのまま実行ファイルの名前になる。ジャッジの package 名に合わせる
    problem = "main" if is_long else contest.name
    command = [str(find_pahcer()), "init", "-p", problem, "-o", objective, "-l", "rust" if is_long else "python"]
    subprocess.run(command + (["-i"] if interactive else []), cwd=contest.directory, check=True, capture_output=True)
    text = config.read_text(encoding="utf-8")
    text = text.replace('problem_name = "main"', f'problem_name = "{contest.name}"')
    text = text.replace("threads = 0", f"threads = {threads}")
    text = text.replace("end_seed = 100", f"end_seed = {cases}")
    # 利用者の PATH に cargo と rustc がなくても pahcer run が動くよう、置き場所を設定に書き込む
    path = json.dumps(f"PATH={find_cargo().parent}:{SYSTEM_PATH}")
    text = text.replace('program = "cargo"\nargs = [', f'program = "env"\nargs = [{path}, "cargo", ')
    if not is_long:
        python = json.dumps(str(find_runtime(runtime)))
        flags = '"-X", "int_max_str_digits=0"'
        text = text.replace(
            'program = "python3"\nargs = ["./main.py"]', f'program = {python}\nargs = [{flags}, "./main.py"]'
        )
        text = text.replace('args = ["python3", "./main.py"]', f'args = [{python}, {flags}, "./main.py"]')
    config.write_text(text, encoding="utf-8")


def run_pahcer(contest: Contest, options: list[str]) -> int:
    """pahcer run を動かし、合計点と、本番のケース数に直した点を出す。順位表と見比べるため。"""
    if not (contest.directory / "pahcer_config.toml").exists():
        raise AtcError(f"{contest.name} に pahcer の設定がない。AHC のフォルダで実行する")
    code = subprocess.run([str(find_pahcer()), "run", *options], cwd=contest.directory, check=False).returncode
    results = sorted((contest.directory / "pahcer" / "json").glob("result_*.json"))
    if code == 0 and results and "--no-result-file" not in options:
        result = json.loads(results[-1].read_text(encoding="utf-8"))
        print(f"合計: {result['total_score']:,} 点（{result['case_count']} ケース）")
        if contest.official_cases:
            scaled = result["total_score"] / result["case_count"] * contest.official_cases
            print(f"本番の {contest.official_cases} ケースに換算: {scaled:,.0f} 点")
    return code


# ---- 解答の土台 ----


def run_git(*args: str) -> str:
    """git の出力。該当するものがなければ空。"""
    done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=False)
    return done.stdout.strip()


def find_published_url(contest: Contest, template: Path) -> str:
    """雛形の、公開済みの版を指す URL。手元と同じ中身が、開始前に公開されていなければ空。

    生成AIで事前に作ったコードは、開始前に公開し、提出コードに URL を書けば使える（docs/agents/ai-rules.md）。
    """
    path = template.relative_to(ROOT).as_posix()
    commit, _, date = run_git("log", "-1", "--format=%H %cI", "--", path).partition(" ")
    repository = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", run_git("remote", "get-url", "origin"))
    if not (commit and repository) or datetime.fromisoformat(date) >= datetime.fromisoformat(contest.start):
        return ""
    # 手元の git の記録では、公開されているかまでは分からない。ログインしていない人に見える中身と比べる
    if fetch(f"https://raw.githubusercontent.com/{repository[1]}/{commit}/{path}") != template.read_bytes():
        return ""
    return f"https://github.com/{repository[1]}/blob/{commit}/{path}"


def describe_templates(contest: Contest) -> str:
    """短期の雛形を、このコンテストで使えるか。始まってからでは公開が間に合わないので、開始前に伝える。"""
    files = sorted(SHORT_TEMPLATES.glob("*.py"))
    unpublished = [f.stem for f in files if not find_published_url(contest, f)]
    if not unpublished:
        return f"雛形 {', '.join(f.stem for f in files)} は公開済みで、開催中に使える"
    return f"まだ公開されていない雛形: {', '.join(unpublished)}。使うなら、commit して開始前に push する"


def place_short_files(contest: Contest, template: str) -> list[str]:
    """短期の解答ファイル。開催中は、公開済みの雛形だけを URL 付きで置く。"""
    source = contest.directory / "main.py"
    if source.exists() and source.stat().st_size > 0:
        return ["main.py は書きかけのものを残した"]
    file = SHORT_TEMPLATES / f"{template}.py"
    text = file.read_text(encoding="utf-8")
    if contest.is_over():
        source.write_text(text, encoding="utf-8")
        return []
    url = find_published_url(contest, file)
    if not url:
        source.write_text("", encoding="utf-8")
        return [
            "main.py は空で作った。雛形は生成AIで作ったもので、開催中に使えるのは開始前に公開した版だけである。"
            f"手元の {template}.py と同じ中身は、開始前に公開されていない"
        ]
    source.write_text(f"# 生成AIで事前に作り、公開しておいたコードを含む: {url}\n{text}", encoding="utf-8")
    return []


def place_long_files(
    contest: Contest, problem: Problem | None, objective: str, scoring: str, interactive: bool, threads: int
) -> None:
    """長期の自律ハーネスを展開する。"""
    directory = contest.directory
    ignored = shutil.ignore_patterns("__pycache__", "target", "*.pyc", "agent")
    shutil.copytree(TEMPLATES / "ahc-long", directory, dirs_exist_ok=True, ignore=ignored)
    values = {
        "NAME": contest.name,
        "START": contest.start,
        "END": contest.end,
        "OBJECTIVE": objective,
        "SCORING": scoring,
        "INTERACTIVE": str(interactive).lower(),
        "THREADS": str(threads),
        "TIME_LIMIT": f"{problem.limit_sec:g}" if problem else "0",
        "ROOT": str(ROOT),
        "HERE": str(directory),
        "CARGO_DIR": str(find_cargo().parent),
        "DATE": datetime.now().astimezone().date().isoformat(),
    }
    agent = TEMPLATES / "ahc-long" / "agent"
    (directory / ".claude").mkdir(exist_ok=True)
    (directory / ".codex").mkdir(exist_ok=True)
    shutil.copyfile(agent / "claude.json", directory / ".claude" / "settings.json")
    shutil.copyfile(agent / "codex.json", directory / ".codex" / "hooks.json")
    for name in ["harness.toml", "ahc", ".claude/settings.json", ".codex/hooks.json"]:
        path = directory / name
        filled = re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], path.read_text(encoding="utf-8"))
        path.write_text(filled, encoding="utf-8")
    # 採点に使う公式ツールの写し。手で pahcer run を回すと、フォルダ直下の vis は作り直される
    (directory / "harness" / "bin").mkdir(exist_ok=True)
    for name in ["gen", "tester" if interactive else "vis"]:
        shutil.copy2(directory / "tools" / "target" / "release" / name, directory / "harness" / "bin" / name)
    # 手で回す pahcer run と、ハーネスの採点は、別の置き場でビルドする。どちらも依存はビルド済みにしておく
    if RUST_CACHE.exists():
        (directory / "work").mkdir(exist_ok=True)
        for target in [directory / "target", directory / "work" / "target"]:
            # -c は APFS の複製。中身を写さないので速く、容量も増えない
            subprocess.run(["cp", "-cpR", str(RUST_CACHE), str(target)], check=True)
    statement = problem.statement if problem else "問題文を取れなかった。ここに貼る。\n"
    (directory / "problem.md").write_text(f"# {contest.title}\n\n{statement}", encoding="utf-8")
