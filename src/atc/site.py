"""atcoder.jp の読み取り。取得と解析を分け、解析は HTML の文字列だけで試せるようにする。"""

import html
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from atc.env import ROOT, AtcError

BASE = "https://atcoder.jp"
USER_AGENT = "atc-local-tools"
TIMEOUT_SEC = 30
SESSION_KEY = "REVEL_SESSION"

LOGIN_HINT = (
    "開催中のコンテストの問題は、ログインしないと読めない。"
    f"ブラウザの Cookie から {SESSION_KEY} の値を写し、リポジトリの .env に「{SESSION_KEY}=値」と書く"
)


@dataclass(frozen=True)
class ContestPage:
    title: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Problem:
    letter: str
    title: str
    limit_sec: float
    samples: list[tuple[str, str]]
    statement: str
    # AHC の公式ローカルツール
    tools_zip: str | None


# ---- 取得 ----


def read_session(env_file: Path = ROOT / ".env") -> str | None:
    if not env_file.exists():
        return None
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except PermissionError:
        # エージェントの sandbox は .env を読ませない。ログインなしで見える範囲だけを使う
        return None
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() == SESSION_KEY and value.strip():
            return value.strip().strip("'\"")
    return None


def open_url(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ja"})
    session = read_session() if url.startswith(BASE + "/") else None
    if session:
        # リダイレクト先へ Cookie を送らないよう、転送されないヘッダとして付ける
        request.add_unredirected_header("Cookie", f"{SESSION_KEY}={session}")
    with urllib.request.urlopen(request, timeout=TIMEOUT_SEC) as response:
        return response.read()


def fetch(url: str) -> bytes | None:
    """中身。存在しないか、見る権限がないときは None。"""
    try:
        return open_url(url)
    except urllib.error.HTTPError as err:
        if err.code in (403, 404):
            return None
        raise AtcError(f"{url} が HTTP {err.code} を返した") from err
    except urllib.error.URLError as err:
        raise AtcError(f"{url} に接続できない: {err.reason}") from err


def fetch_page(path: str) -> str | None:
    """atcoder.jp のページの HTML。存在しないか、ログインしないと見えないときは None。"""
    body = fetch(BASE + path)
    # 改行を LF にそろえる。CRLF のままだとサンプルの入力にも混ざる
    return body.decode("utf-8").replace("\r\n", "\n") if body is not None else None


def fetch_contest(name: str) -> ContestPage:
    page = fetch_page(f"/contests/{name}?lang=ja")
    if page is None:
        raise AtcError(f"コンテストが見つからない: {name}")
    return parse_contest(page)


def fetch_problems(name: str) -> list[Problem]:
    page = fetch_page(f"/contests/{name}/tasks_print?lang=ja")
    return parse_problems(page) if page else []


def fetch_screens(name: str) -> dict[str, str]:
    page = fetch_page(f"/contests/{name}/tasks?lang=ja")
    return parse_screens(page) if page else {}


# ---- 解析 ----


def strip_tags(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def parse_contest(page: str) -> ContestPage:
    title = re.search(r"<title>(.*?)</title>", page, re.DOTALL)
    times = re.findall(r"class=['\"]fixtime fixtime-full['\"]>([^<]+)<", page)
    if not title or len(times) < 2:
        raise AtcError("コンテストのページから開催時刻を読めない。ページの形が変わった可能性がある")
    start, end = (datetime.strptime(t.strip(), "%Y-%m-%d %H:%M:%S%z") for t in times[:2])
    return ContestPage(strip_tags(title[1]).strip().removesuffix(" - AtCoder"), start, end)


def parse_screens(page: str) -> dict[str, str]:
    """記号から、提出ページで使う問題の名前を引く表。例: {"a": "abc489_a"}"""
    rows = re.findall(r'<td class="text-center no-break"><a href="/contests/[^/]+/tasks/([^"]+)">([^<]+)</a>', page)
    return {letter.strip().lower(): screen for screen, letter in rows}


def parse_problems(page: str) -> list[Problem]:
    problems = []
    for block in page.split('<span class="h2">')[1:]:
        letter, _, title = strip_tags(block.split("</span>", 1)[0]).partition(" - ")
        limit = re.search(r"(?:実行時間制限|Time Limit):\s*([\d.]+)\s*(sec|ms)", block)
        body = block.split('<div id="task-statement">', 1)[-1].split('<span class="lang-en">', 1)[0]
        problems.append(
            Problem(
                letter=letter.strip().lower(),
                title=title.strip(),
                limit_sec=float(limit[1]) / (1000 if limit[2] == "ms" else 1) if limit else 2.0,
                samples=parse_samples(body),
                statement=convert_statement(body),
                tools_zip=find_tools_zip(body),
            )
        )
    return problems


def parse_samples(body: str) -> list[tuple[str, str]]:
    # 見出しの直後の pre だけを採る。次の見出しをまたぐと、別の例の中身を拾ってしまう
    pattern = r"<h3>\s*(入力例|出力例|Sample Input|Sample Output)\s*(\d*)\s*</h3>((?:(?!<h3).)*?)<pre[^>]*>(.*?)</pre>"
    found: dict[str, dict[str, str]] = {"in": {}, "out": {}}
    for kind, number, _, text in re.findall(pattern, body, re.DOTALL):
        side = "in" if kind in ("入力例", "Sample Input") else "out"
        found[side].setdefault(number or "1", strip_tags(text).lstrip("\n"))
    return [(found["in"][n], found["out"][n]) for n in found["in"] if n in found["out"]]


def find_tools_zip(page: str) -> str | None:
    """公式ローカルツールの zip。Windows 用のバイナリは除く。"""
    links = re.findall(r'href="(https://img\.atcoder\.jp/[^"]+\.zip)"', page)
    return next((link for link in links if not link.endswith("_windows.zip")), None)


def detect_scoring(statement: str) -> tuple[str, str] | None:
    """得点の向き（max / min）と、順位の決まり方（absolute / relative）。読み取れなければ None。

    AHC050〜075 の 26 回で、最小化の問題は必ず「絶対スコアは小さ…」と書かれていた。
    「危険度を小さくせよ」のような目的の文は、得点の向きと逆のことがあるので見ない。
    """
    if "提出の得点" not in statement:
        return None
    objective = "min" if re.search(r"絶対スコア[はの]小さ", statement) else "max"
    return objective, "relative" if "相対評価" in statement else "absolute"


def count_official_cases(statement: str) -> int:
    """順位表の点に使われるケース数。読み取れなければ 0。"""
    found = re.search(r"合計で\s*(\d+)\s*個のテストケース", statement)
    return int(found[1]) if found else 0


def convert_statement(body: str) -> str:
    """問題文を Markdown に直す。数式は KaTeX のまま $ で囲む。"""
    text = re.sub(r"<var>(.*?)</var>", r"$\1$", body, flags=re.DOTALL)
    text = re.sub(r'<img[^>]*src="([^"]+)"[^>]*>', r"![図](\1)", text)
    text = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"[\2](\1)", text, flags=re.DOTALL)
    text = re.sub(r"<h([2-5])[^>]*>(.*?)</h\1>", lambda m: f"\n{'#' * (int(m[1]) - 1)} {m[2]}\n", text, flags=re.DOTALL)
    text = re.sub(r"<pre[^>]*>(.*?)</pre>", lambda m: f"\n```\n{m[1].strip()}\n```\n", text, flags=re.DOTALL)
    text = re.sub(r"<code>(.*?)</code>", r"`\1`", text, flags=re.DOTALL)
    text = re.sub(r"<li[^>]*>", "\n- ", text)
    text = re.sub(r"</t[hd]>\s*<t[hd][^>]*>", " | ", text)
    text = re.sub(r"<tr[^>]*>", "\n", text)
    text = re.sub(r"</p>|<br\s*/?>|</ul>|</ol>|</table>", "\n", text)
    return re.sub(r"\n[ \t]*\n\s*\n", "\n\n", strip_tags(text)).strip() + "\n"
