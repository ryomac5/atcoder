#!/usr/bin/env python3
"""採点の道具・台帳・最良の版を、エージェントの書き換えから守る PreToolUse hook。Claude Code と Codex で共用する。

macOS に付属の python3（3.9）で動くように書く。exit 2 で止まり、stderr が理由として伝わる。
シェルとスクリプトは、エージェントが普段使う書き方だけを読む。凝った書き方は読み切れない。
最後の守りは、採点のたびに行う harness.lock との照合と、最良の版の復元である。
"""

import json
import os
import re
import shlex
import sys
from itertools import dropwhile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 準備中も守る。台帳は ./ahc だけが書く
ALWAYS = (".claude/", ".codex/", "registry/", "harness.lock")
# lock の後に守る
LOCKED = (
    "harness/",
    "tools/",
    "prompts/",
    "ahc",
    "harness.toml",
    "pahcer_config.toml",
    "PROGRAM.md",
    "Cargo.toml",
    "Cargo.lock",
    "src/main.rs",
)

COMMANDS_ALWAYS = [
    (r"\bgit\s+push\b", "開催中のコードを外へ出さない。push は利用者が行う"),
    (r"\bgh\s+(gist|repo|pr|issue|release)\s+(create|edit|comment|upload)\b", "開催中のコードを外へ出さない"),
    (r"\bahc\s+unlock\b", "lock を外すのは利用者だけ"),
]
COMMANDS_LOCKED = [
    (r"\bpahcer\s+run\b", "同時に走ると採点が狂う。./ahc try か ./ahc eval を使う"),
]

# 引数のどれを書き換えるか。写すコマンドは写す先だけで、最良の版を写して使うのはよい
WRITES_LAST = ("cp", "install", "rsync", "ln")
WRITES_ALL = ("mv", "rm", "tee", "truncate", "touch")
IN_PLACE = ("sed", "perl", "gsed")
SCRIPTS = ("python", "python3", "perl", "ruby", "node")

# Codex の apply_patch はパスを引数に持たず、本文に書く
PATCH_PATH = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)
HEREDOC = re.compile(r"([^\n;|&]*)<<-?[ \t]*(['\"]?)(\w+)\2([^\n]*)\n(.*?)\n[ \t]*\3(?=\n|$)", re.DOTALL)

# スクリプトの中で、ファイルに書く呼び出し。引数は文字列か、文字列を入れた変数
TARGET = r"""(?:["'](?P<path>[^"'\n]+)["']|(?P<name>\w+))"""
SCRIPT_WRITES = [
    re.compile(r"\bopen\(\s*" + TARGET + r"""\s*,\s*(?:mode\s*=\s*)?["'][wax]"""),
    re.compile(r"\bPath\(\s*" + TARGET + r"\s*\)\s*\.(?:write_\w+|unlink|rename|replace)\("),
    re.compile(r"\b(?P<name>\w+)\.(?:write_text|write_bytes|unlink)\("),
    re.compile(r"\bshutil\.\w+\([^,\n]+,\s*" + TARGET),
]
ASSIGNED = re.compile(r"""(\w+)\s*=\s*(?:\w+\()?["']([^"'\n]+)["']""")


def list_edited(tool_input):
    """ファイルを編集するツールが書き込む先。"""
    paths = [tool_input.get("file_path"), tool_input.get("notebook_path")]
    for value in tool_input.values():
        if isinstance(value, str):
            paths += PATCH_PATH.findall(value)
    return [p.strip() for p in paths if p and p.strip()]


def list_written(command):
    """シェルのコマンドが書き込む先。"""
    paths = PATCH_PATH.findall(command)

    def take_body(match):
        # python などに渡す中身はスクリプトとして読む。cat などに渡す中身はただの文章なので捨てる
        if any(re.search(rf"\b{name}\b", match[1]) for name in SCRIPTS):
            paths.extend(list_script_writes(match[5]))
        return match[1] + match[4]

    for words in split_commands(HEREDOC.sub(take_body, command)):
        for i, word in enumerate(words[:-1]):
            if word in (">", ">>", ">|", "&>"):
                paths.append(words[i + 1])
        if not words:
            continue
        name = os.path.basename(words[0])
        # macOS の sed -i '' の空の引数は、パスではない
        args = [w for w in words[1:] if w and not w.startswith("-")]
        if name in ("bash", "sh", "zsh", "env", "sudo", "xargs", "time"):
            # 中に包まれたコマンドも読む
            for word in args:
                paths += list_written(word) if " " in word else []
            if name in ("env", "sudo", "xargs", "time"):
                paths += list_written(shlex.join(args))
        elif name in WRITES_LAST:
            paths += args[-1:]
        elif name in WRITES_ALL or (name in IN_PLACE and any(re.match(r"-\w*i", w) for w in words)):
            paths += args
        elif name in SCRIPTS:
            for word in args:
                paths += list_script_writes(word)
    return paths


def split_commands(command):
    """; や && で区切ったコマンドごとの単語。引用の中の改行や記号では区切らない。"""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands = [[]]  # type: list[list[str]]
    try:
        for token in lexer:
            if token and set(token) <= set(";&|()\n") and token != "&>":
                commands.append([])
            else:
                commands[-1].append(token)
    except ValueError:
        pass  # 引用が閉じていない。読めた所までを見る
    # 先頭の環境変数は飛ばす
    return [list(dropwhile(lambda word: re.match(r"\w+=", word), words)) for words in commands]


def list_script_writes(script):
    """python などのスクリプトが書き込む先。"""
    values = dict(ASSIGNED.findall(script))
    paths = []
    for pattern in SCRIPT_WRITES:
        for match in pattern.finditer(script):
            found = match.groupdict()
            paths.append(found.get("path") or values.get(found["name"]))
    return [p for p in paths if p]


def find_protected(path, cwd, locked):
    """守る対象なら、その名前。"""
    target = Path(os.path.normpath(os.path.join(cwd, path))).resolve()
    if target == ROOT or target in ROOT.parents:
        return "コンテストのフォルダ全体"
    try:
        relative = target.relative_to(ROOT).as_posix()
    except ValueError:
        return None
    for name in ALWAYS + (LOCKED if locked else ()):
        if relative == name.rstrip("/") or (name.endswith("/") and relative.startswith(name)):
            return relative
    return None


def find_reason(event, locked):
    """止める理由。止めないなら None。"""
    tool_input = event.get("tool_input") or {}
    command = tool_input.get("command")
    if isinstance(command, list):
        command = shlex.join(command)
    if command:
        for pattern, reason in COMMANDS_ALWAYS + (COMMANDS_LOCKED if locked else []):
            if re.search(pattern, command):
                return reason
        paths = list_written(command)
    else:
        paths = list_edited(tool_input)
    for path in paths:
        name = find_protected(path, event.get("cwd") or str(ROOT), locked)
        if name:
            return f"{name} は書き換えられない。候補は workers/<ID>/ に書く。設定を変えたいときは利用者に相談する"
    return None


def main():
    reason = find_reason(json.load(sys.stdin), (ROOT / "harness.lock").exists())
    if reason:
        print(f"[guard] {reason}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
