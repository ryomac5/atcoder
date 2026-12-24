"""定数の一括調整。ソースの印を付けた定数だけを Optuna で動かし、一番良い組を新しいソースに書く。

印の書き方（Rust の定数の行末に置く）:
    const T_START: f64 = 100.0; // tune: 1..1000 log
    const WIDTH: usize = 20; // tune: 5..100

ここで良く見えた組は、調整に使った入力に合っているだけかもしれない。採否は ./ahc eval で新しい入力を使って決める。
"""

import re
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean

import optuna

from harness.core import WORK, HarnessError, hold_machine, load_config, verify_lock
from harness.evaluate import take_seeds
from harness.judge import measure_diffs
from harness.runner import Case, build, check_source, make_inputs, run_cases

MARK = re.compile(
    r"^(?P<head>\s*(?:pub\s+)?const\s+(?P<name>\w+)\s*:\s*(?P<type>\w+)\s*=\s*)(?P<value>[^;]+)"
    r"(?P<tail>;\s*//\s*tune:\s*(?P<low>\S+?)\.\.(?P<high>\S+)(?P<log>\s+log)?.*)$",
    re.MULTILINE,
)

# 点の出ない組に与える差（%）。どんな悪い組よりも悪くする
BROKEN = -100.0


@dataclass(frozen=True)
class Knob:
    name: str
    is_float: bool
    value: float
    low: float
    high: float
    log: bool

    def suggest(self, trial: optuna.Trial) -> float:
        if self.is_float:
            return trial.suggest_float(self.name, self.low, self.high, log=self.log)
        return trial.suggest_int(self.name, int(self.low), int(self.high), log=self.log)


def find_knobs(text: str) -> list[Knob]:
    return [
        Knob(
            name=m["name"],
            is_float=m["type"].startswith("f"),
            value=float(m["value"].strip().replace("_", "")),
            low=float(m["low"].replace("_", "")),
            high=float(m["high"].replace("_", "")),
            log=bool(m["log"]),
        )
        for m in MARK.finditer(text)
    ]


def apply_values(text: str, values: dict[str, float]) -> str:
    def replace(match: re.Match[str]) -> str:
        value = values[match["name"]]
        shown = repr(float(value)) if match["type"].startswith("f") else str(int(value))
        return match["head"] + shown + match["tail"]

    return MARK.sub(replace, text)


def tune(source: Path, minutes: float, cases: int) -> Path:
    config = load_config()
    verify_lock()
    check_source(source)
    text = source.read_text(encoding="utf-8")
    knobs = find_knobs(text)
    if not knobs:
        raise HarnessError("印の付いた定数がない。行末に // tune: 下限..上限 と書く（桁で動かすなら log を足す）")
    folder = WORK / "tune"
    folder.mkdir(parents=True, exist_ok=True)
    result = source.with_name(f"{source.stem}.tuned.rs")

    with hold_machine(f"{source} の定数の調整"):
        inputs = make_inputs(take_seeds(cases), folder / "inputs")
        base = run_cases(config, build(source, config), inputs, folder / "base", 0, cases)
        if not all(c.ok for c in base):
            raise HarnessError("調整の前の版で点が出ないケースがある")

        def objective(trial: optuna.Trial) -> float:
            draft = folder / "draft.rs"
            draft.write_text(apply_values(text, {k.name: k.suggest(trial) for k in knobs}), encoding="utf-8")
            binary = build(draft, config)
            done: list[Case] = []
            diffs: list[float] = []
            block = config.threads * 2
            for start in range(0, cases, block):
                done += run_cases(config, binary, inputs, folder / "cand", start, min(start + block, cases))
                if any(not c.ok or c.sec > config.time_limit_sec for c in done):
                    return BROKEN
                pairs = zip(base[: len(done)], done, strict=True)
                scores = [(b.score, c.score) for b, c in pairs]
                diffs = measure_diffs([b for b, _ in scores], [c for _, c in scores], config.objective, config.scoring)
                for i, diff in enumerate(diffs[start:], start):
                    trial.report(diff, i)
                if trial.should_prune():
                    return fmean(diffs)
            return fmean(diffs)

        optuna.logging.set_verbosity(optuna.logging.WARNING)
        warnings.filterwarnings("ignore", category=optuna.exceptions.ExperimentalWarning)
        # ケースごとの差の検定で、見込みのない組を途中で止める
        pruner = optuna.pruners.WilcoxonPruner(p_threshold=0.1)
        study = optuna.create_study(direction="maximize", pruner=pruner, sampler=optuna.samplers.TPESampler(seed=0))
        study.enqueue_trial({k.name: k.value if k.is_float else int(k.value) for k in knobs})
        began = time.monotonic()

        def report(study: optuna.Study, trial: optuna.trial.FrozenTrial) -> None:
            passed = (time.monotonic() - began) / 60
            if trial.number % 5 == 0:
                print(f"  {trial.number + 1} 組目、{passed:.0f} 分、最良 {study.best_value:+.3f}%", flush=True)

        study.optimize(objective, timeout=minutes * 60, callbacks=[report])

    result.write_text(apply_values(text, study.best_params), encoding="utf-8")
    print(f"{len(study.trials)} 組を試した。調整に使った入力での差は {study.best_value:+.3f}%")
    for knob in knobs:
        print(f"  {knob.name}: {knob.value:g} → {study.best_params[knob.name]:g}")
    print(f"書き出した: {result}。./ahc eval --kind param で、新しい入力での採否を決める")
    return result
