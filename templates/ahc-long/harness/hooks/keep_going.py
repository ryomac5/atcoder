#!/usr/bin/env python3
"""自律の段階で、何も動いていないまま指揮役が返答を終えるのを止める Stop hook。Claude Code と Codex で共用する。

通すのは次のどれか。
  - lock の前（準備は利用者と話しながら進める）
  - STOP がある（./ahc stop）、または開催時間が終わった
  - 裏で採点か担当が動いている（終わればセッションが起こされる）
  - 採点が 1 件も増えないまま、続けて LIMIT 回止めた（進められない事情がある）

macOS に付属の python3（3.9）で動くように書く。
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIMIT = 6

MESSAGE = """[keep_going] 自律の段階で、裏で動いているものがない。返答を終えずに続ける。
1. ./ahc status で、停滞・注意・残り時間を見る
2. 次の案を選び、./ahc eval を裏で動かす。または workers/<ID>/STRATEGY.md を書いて ./ahc worker <ID> を裏で動かす
3. 案が尽きたら、prompts/skeptic.md の役で前提を疑う案を出し、ideas/INDEX.md に足す
提出や判断を利用者に頼んでいる間も、答えによらない作業を進める。
利用者が止めてほしいと言ったときだけ ./ahc stop を実行してから終える。"""


def is_alive(pid_file):
    try:
        os.kill(int(pid_file.read_text(encoding="utf-8")), 0)
    except (ValueError, ProcessLookupError):
        return False
    except PermissionError:
        pass
    return True


def count_lines(path):
    return sum(1 for _ in path.open(encoding="utf-8")) if path.exists() else 0


def should_continue(event, root=ROOT, now=None):
    if not (root / "harness.lock").exists() or (root / "STOP").exists():
        return False
    state = json.loads((root / "registry" / "state.json").read_text(encoding="utf-8"))
    if (now or datetime.now().astimezone()) >= datetime.fromisoformat(state["end"]):
        return False
    if event.get("background_tasks"):
        return False
    if any(is_alive(p) for p in (root / "work" / "workers").glob("*.pid")):
        return False

    # 進まないのに止め続けると、利用枠だけが減る。採点が増えたら数え直す
    memo = root / "work" / "keep_going.json"
    done = count_lines(root / "registry" / "experiments.jsonl")
    last = json.loads(memo.read_text(encoding="utf-8")) if memo.exists() else {"done": -1, "blocked": 0}
    blocked = last["blocked"] + 1 if last["done"] == done else 1
    memo.parent.mkdir(exist_ok=True)
    memo.write_text(json.dumps({"done": done, "blocked": blocked if blocked <= LIMIT else 0}), encoding="utf-8")
    return blocked <= LIMIT


def main():
    if should_continue(json.load(sys.stdin)):
        print(MESSAGE, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
