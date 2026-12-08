"""A trial: one set-up of the tool, run over a whole form, measured, and kept in its own folder.

    data/trials/
      index.csv                    one line per run, for a quick look
      baseline/                    a set-up, by the name it was given
        20261208-101500/           one run of it
          setup.json               what was run: commit, prompts, models, pinned policies, parts switched on
          answers.json             every question's answer, with its claims and quotes
          scores.json              labelled questions against the answer key; unseen ones as the second reader saw them
          report.txt               the numbers, as printed

A run is named `baseline@20261208-101500`; `baseline` alone means its latest run. Running a set-up
again adds a run beside the earlier ones, so a code change can be compared with what came before.
Nothing here touches a review's stored findings or decisions.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from readily.domain import Finding, Verdict
from readily.infra.codec import decode, encode
from readily.measure.evaluate import Outcome, _natural
from readily.measure.judge import Opinion
from readily.measure.stats import NAMES

ROOT = Path("data/trials")


@dataclass(frozen=True)
class Setup:
    name: str
    when: str
    commit: str
    prompts: str
    writer: str  # the writing model
    decider: str  # the decision model, or "" when none was used
    pinned: tuple[str, ...]
    parts: tuple[str, ...]  # uses of the decision model that were switched on
    likely: float
    related: float
    note: str = ""


@dataclass(frozen=True)
class Trial:
    setup: Setup
    answers: Mapping[str, Finding | None]  # every question; None where the tool failed
    outcomes: Mapping[str, Outcome]  # labelled questions, against the answer key
    opinions: Mapping[str, Opinion]  # unseen questions, as the second reader saw them
    report: str = ""

    @property
    def stamp(self) -> str:
        """ "2026-12-08T10:15:00+00:00" -> "20261208-101500" """
        return self.setup.when[:19].replace("-", "").replace(":", "").replace("T", "-")

    @property
    def ref(self) -> str:
        return f"{self.setup.name}@{self.stamp}"

    def headline(self) -> dict[str, int]:
        """The numbers that sum a trial up, in a fixed order."""
        answered = [finding for finding in self.answers.values() if finding]
        verdicts = {NAMES[verdict]: sum(f.verdict is verdict for f in answered) for verdict in NAMES}
        labelled = {outcome.value.replace("_", " "): _count(self.outcomes.values(), outcome) for outcome in Outcome}
        unseen = {
            f"unseen: {outcome.value.replace('_', ' ')}": _count((o.outcome for o in self.opinions.values()), outcome)
            for outcome in (Outcome.AGREE, Outcome.TOO_GENEROUS, Outcome.TOO_STRICT)
        }
        return {**verdicts, **labelled, **unseen}


def _count(values, wanted) -> int:
    return sum(1 for value in values if value == wanted)


class Trials:
    """The folder of trials. The only class that knows how a run is laid out on disk."""

    def __init__(self, root: Path = ROOT):
        self._root = root

    def save(self, trial: Trial) -> Path:
        folder = self._root / trial.setup.name / trial.stamp
        folder.mkdir(parents=True, exist_ok=True)
        _write(folder / "setup.json", encode(trial.setup))
        _write(folder / "answers.json", {q: encode(finding) if finding else None for q, finding in trial.answers.items()})
        _write(folder / "scores.json", {"labelled": dict(trial.outcomes), "unseen": {q: encode(o) for q, o in trial.opinions.items()}})
        (folder / "report.txt").write_text(trial.report + "\n")
        self._index()
        return folder

    def load(self, ref: str) -> Trial:
        folder = self.folder(ref)
        scores = _read(folder / "scores.json")
        return Trial(
            setup=decode(Setup, _read(folder / "setup.json")),
            answers={q: decode(Finding, body) if body else None for q, body in _read(folder / "answers.json").items()},
            outcomes={q: Outcome(found) for q, found in scores["labelled"].items()},
            opinions={q: decode(Opinion, body) for q, body in scores["unseen"].items()},
            report=(folder / "report.txt").read_text(),
        )

    def folder(self, ref: str) -> Path:
        """Where a run is kept. `name` means its latest run; `name@stamp` means that one."""
        name, _, stamp = ref.partition("@")
        runs = self.runs(name)
        if not runs or (stamp and stamp not in runs):
            raise FileNotFoundError(f"no trial {ref!r}; there are: {', '.join(self.names()) or 'none yet'}")
        return self._root / name / (stamp or runs[-1])

    def names(self) -> list[str]:
        return sorted(folder.name for folder in self._root.glob("*") if self.runs(folder.name))

    def runs(self, name: str) -> list[str]:
        """The runs of one set-up, oldest first."""
        return sorted(folder.name for folder in (self._root / name).glob("*") if (folder / "setup.json").exists())

    def _index(self) -> None:
        """Rewrite index.csv from every run on disk, so it never drifts from the folders."""
        rows = []
        for name in self.names():
            for stamp in self.runs(name):
                run = self.load(f"{name}@{stamp}")
                rows.append({"trial": name, "run": stamp, "commit": run.setup.commit, "pinned": " ".join(run.setup.pinned),
                             "decision model": " ".join(run.setup.parts), **run.headline(), "folder": str(self._root / name / stamp)})
        with (self._root / "index.csv").open("w", newline="") as file:
            sheet = csv.DictWriter(file, fieldnames=list(rows[0]))
            sheet.writeheader()
            sheet.writerows(rows)


def listing(trials: Trials) -> str:
    """Every set-up with its latest run: the numbers that matter, and where the run is kept."""
    lines = [f"{'trial':<16}{'runs':>5}{'agree':>7}{'strict':>8}{'generous':>10}{'found':>7}{'partly':>8}{'not found':>11}{'conflict':>10}   kept in"]
    for name in trials.names():
        h = trials.load(name).headline()
        lines.append(
            f"{name:<16}{len(trials.runs(name)):>5}{h['agree']:>7}{h['too strict']:>8}{h['too generous']:>10}"
            f"{h['evidence found']:>7}{h['partly found']:>8}{h['not found']:>11}{h['conflict']:>10}   {trials.folder(name)}"
        )
    return "\n".join(lines) if len(lines) > 1 else "no trials yet; run: python -m readily trial run baseline"


def _write(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=1))


def _read(path: Path):
    return json.loads(path.read_text())


def compare(before: Trial, after: Trial, show: int = 12) -> str:
    """Two trials side by side, then what was fixed, what broke, and which answers changed."""
    a, b = before.headline(), after.headline()
    wide = max(len(key) for key in a) + 2
    lines = [f"before: {before.ref}", f"after:  {after.ref}", "", f"{'':<{wide}}{'before':>8}{'after':>8}"]
    for key in a:
        lines.append(f"{key:<{wide}}{a[key]:>8}{b.get(key, 0):>8}" + ("" if a[key] == b.get(key) else f"   {b.get(key, 0) - a[key]:+d}"))

    agree = Outcome.AGREE
    both = [q for q in after.outcomes if q in before.outcomes]
    fixed = sorted((q for q in both if after.outcomes[q] is agree and before.outcomes[q] is not agree), key=_natural)
    broken = sorted((q for q in both if after.outcomes[q] is not agree and before.outcomes[q] is agree), key=_natural)
    lines += ["", f"labelled questions fixed ({len(fixed)}): {' '.join(fixed) or 'none'}", f"labelled questions broken ({len(broken)}): {' '.join(broken) or 'none'}"]

    changed = [
        f"{q}: {_said(before.answers[q])} → {_said(after.answers[q])}"
        for q in sorted(after.answers, key=_natural)
        if q in before.answers and _verdict(before.answers[q]) != _verdict(after.answers[q])
    ]
    lines += ["", f"answers that changed: {len(changed)} of {len(after.answers)}"] + [f"  {line}" for line in changed[:show]]
    if len(changed) > show:
        lines.append(f"  and {len(changed) - show} more")
    return "\n".join(lines)


def _verdict(finding: Finding | None) -> Verdict | None:
    return finding.verdict if finding else None


def _said(finding: Finding | None) -> str:
    return NAMES[finding.verdict] if finding else "could not assess"
