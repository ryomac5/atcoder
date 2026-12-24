#!/usr/bin/env python3
"""開催中の、生成AIが禁止されたコンテストを、エージェントに触らせない hook。Claude Code と Codex で共用する。

contests/<名前>/contest.json の ai が forbidden で、いまが開催時間の中なら止める。終了後は止めない。
  - そのコンテストのフォルダで起動したとき: 質問もツールもすべて止める
  - ほかの場所で起動したとき: そのコンテストに触れるツールだけを止める

macOS に付属の python3（3.9）で動くように書く。exit 2 で止まり、stderr が理由として伝わる。
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

CONTESTS = Path(__file__).resolve().parents[3] / "contests"

# 名前を書かずに、開催中のコンテストへ触れうる操作
INDIRECT = [
    # フォルダ全体を対象にするもの。contests/ahc080 のように 1 つを指していれば、名前の照合だけで決める
    re.compile(r"\bcontests\b(?!/\w)"),
    # コンテストを指定しない ./atc。いまいるコンテストか、最後に作ったものが対象になる
    re.compile(r"\batc\s+(test|submit)\b(?![^|;&]*\s(-c|--contest)\b)"),
]

# 編集するツールが、書き込む文章を入れる欄。説明文に名前が出てくるだけの編集まで止めない
CONTENT_KEYS = ("content", "old_string", "new_string", "new_source")


def find_running(now):
    """生成AIが禁止された、開催中のコンテストの名前。情報が読めないものは、開催中とみなす。"""
    running = []
    for info in sorted(CONTESTS.glob("*/contest.json")):
        try:
            contest = json.loads(info.read_text(encoding="utf-8"))
            active = contest["ai"] == "forbidden" and datetime.fromisoformat(
                contest["start"]
            ) <= now < datetime.fromisoformat(contest["end"])
        except (ValueError, KeyError, TypeError):
            active = True
        if active:
            running.append(info.parent.name)
    return running


def find_reason(event, running, contests=CONTESTS):
    """止める理由になるコンテストの名前。止めないなら None。"""
    cwd = Path(event.get("cwd") or ".").resolve()
    for name in running:
        folder = contests / name
        if cwd == folder or folder in cwd.parents:
            return name
    if event.get("hook_event_name") == "UserPromptSubmit" or not running:
        return None
    tool_input = {k: v for k, v in (event.get("tool_input") or {}).items() if k not in CONTENT_KEYS}
    text = json.dumps(tool_input, ensure_ascii=False)
    for name in running:
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, re.IGNORECASE):
            return name
    return running[0] if any(pattern.search(text) for pattern in INDIRECT) else None


def main():
    event = json.load(sys.stdin)
    name = find_reason(event, find_running(datetime.now().astimezone()))
    if name:
        print(
            f"[ai_guard] {name} は開催中で、生成AIの使用が禁止されています。終了するまで手伝えません。",
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
