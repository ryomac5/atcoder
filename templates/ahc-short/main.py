import sys
import time

TIME_LIMIT = 1.8  # 秒。実行時間制限に合わせて調整する
START = time.perf_counter()
readline = sys.stdin.readline


def elapsed() -> float:
    return time.perf_counter() - START


def debug(*args: object) -> None:
    print(*args, file=sys.stderr)


def main() -> None:
    # TODO: 入力を読む
    n = int(readline())
    # TODO: 解く
    # TODO: 出力する
    print(n)


if __name__ == "__main__":
    main()
