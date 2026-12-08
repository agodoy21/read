"""Measure the tool against answers a person has written down.

One CSV holds the answer key. Each question in it belongs to one of two sets: `tune`, which we
read and fix the tool against, and `sealed`, which we only count. A run assesses a set afresh,
compares every answer with its label, and is appended to a history, so a change is always
compared with the run before it.

Nothing here reads or writes the app's findings or decisions: a measurement never touches a review.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from readily import errors
from readily.domain import Citation, Finding, Requirement, Verdict
from readily.errors import ReadilyError

log = logging.getLogger(__name__)

COLUMNS = ("question", "split", "verdict", "policy", "page", "note", "text")


class Split(StrEnum):
    TUNE = "tune"  # we read these, argue about them, and fix the tool against them
    SEALED = "sealed"  # we only count these


class Outcome(StrEnum):
    AGREE = "agree"
    TOO_GENEROUS = "too_generous"  # claims more than a careful reader accepts: how findings happen
    TOO_STRICT = "too_strict"  # misses what is there: how trust is lost
    OTHER_PLACE = "other_place"  # same verdict, but a quote from a place the key does not list: a person should look
    UNASSESSED = "unassessed"  # the tool failed on the question; never counted as an answer


@dataclass(frozen=True)
class Label:
    """What a person who knows the subject says about one question."""

    question: str  # "Q12"
    split: Split
    verdict: Verdict
    places: frozenset[tuple[str, int]] = frozenset()  # accepted (policy number, page)
    note: str = ""


class LabelError(ReadilyError, ValueError):
    """The answer key has a line that cannot be used. The message names the line."""


class Labels:
    """The answer key. The only class that knows the file's format."""

    def __init__(
        self,
        labels: Iterable[Label],
        unlabelled: Collection[str] = (),
        sets: Mapping[str, Split] | None = None,
        quotes: Mapping[str, Collection[tuple[str, str]]] | None = None,
    ):
        self._by_question = {label.question: label for label in labels}
        self.unlabelled = frozenset(unlabelled)  # questions in the file that nobody has answered yet
        self._sets = dict(sets) if sets else {question: label.split for question, label in self._by_question.items()}
        self._quotes = {question: tuple(found) for question, found in (quotes or {}).items()}

    @classmethod
    def read(cls, path: Path) -> Labels:
        """Rows for one question are merged, so a question with two valid places has two rows."""
        merged: dict[str, Label] = {}
        blank: set[str] = set()
        sets: dict[str, Split] = {}
        quotes: dict[str, list[tuple[str, str]]] = {}
        with path.open(newline="", encoding="utf-8-sig") as file:
            for line, row in enumerate(csv.DictReader(file), start=2):
                question = (row.get("question") or "").strip()
                if not question:
                    continue
                if (named := (row.get("split") or "").strip().lower()) in Split._value2member_map_:
                    sets[question] = Split(named)
                if (row.get("quote") or "").strip() and (row.get("policy") or "").strip():
                    quotes.setdefault(question, []).append((row["policy"].strip(), row["quote"]))
                if not (row.get("verdict") or "").strip():
                    blank.add(question)
                    continue
                label, earlier = _label(question, row, line), merged.get(question)
                if earlier and (earlier.split, earlier.verdict) != (label.split, label.verdict):
                    raise LabelError(f"line {line}: {question} is already {earlier.split} / {earlier.verdict}")
                merged[question] = replace(label, places=label.places | earlier.places) if earlier else label
        return cls(merged.values(), blank - merged.keys(), sets, quotes)

    def of(self, split: Split) -> dict[str, Label]:
        return {question: label for question, label in self._by_question.items() if label.split is split}

    def questions(self, split: Split) -> frozenset[str]:
        """Every question the file places in a set, answered or not. The sealed set is mostly unanswered."""
        return frozenset(question for question, named in self._sets.items() if named is split)

    def accepted(self, split: Split) -> dict[str, tuple[tuple[str, str], ...]]:
        """For each question of a set that the key calls met or partial: the (policy, quote) pairs it accepts as evidence."""
        proven = {q for q, label in self.of(split).items() if label.verdict in (Verdict.MET, Verdict.PARTIAL)}
        return {question: found for question, found in self._quotes.items() if question in proven}

    @staticmethod
    def blank(requirements: Iterable[Requirement], tune: Collection[str] | None = None) -> str:
        """An empty answer key: every question with its set filled in, the rest for a person.

        `tune` names the questions already looked at. Without it, each question is placed by a
        hash of its text, so the split is the same every time and nobody picks it.
        """
        out = io.StringIO()
        sheet = csv.writer(out)
        sheet.writerow(COLUMNS)
        for requirement in requirements:
            split = _split_for(requirement, tune)
            sheet.writerow([requirement.label, split, "", "", "", "", " ".join(requirement.text.split())])
        return out.getvalue()


def _split_for(requirement: Requirement, tune: Collection[str] | None) -> Split:
    if tune is not None:
        return Split.TUNE if requirement.label in tune else Split.SEALED
    odd = int(hashlib.sha256(requirement.id.encode()).hexdigest(), 16) % 2
    return Split.SEALED if odd else Split.TUNE


def _label(question: str, row: Mapping[str, str], line: int) -> Label:
    def cell(name: str) -> str:
        return (row.get(name) or "").strip()

    try:
        split = Split(cell("split").lower())
        verdict = Verdict(cell("verdict").lower().replace(" ", "_"))
    except ValueError as error:
        raise LabelError(f"line {line}: {error}") from error
    policy, page = cell("policy"), cell("page")
    if bool(policy) != bool(page) or (page and not page.isdigit()):
        raise LabelError(f"line {line}: give a policy and a page number together, or neither")
    if verdict is Verdict.NOT_FOUND and policy:
        raise LabelError(f"line {line}: {question} is not found, so it cannot name a place")
    if verdict is not Verdict.NOT_FOUND and not policy:
        raise LabelError(f"line {line}: {question} is {verdict}, so say where: a policy and a page")
    places = frozenset({(policy, int(page))}) if policy else frozenset()
    return Label(question, split, verdict, places, cell("note"))


# From most to least cautious. The tool above the label is too generous; below it, too strict.
_CAUTION = {Verdict.CONFLICT: 0, Verdict.NOT_FOUND: 1, Verdict.PARTIAL: 2, Verdict.MET: 3}


class Judge:
    """Compares one answer with its label. No model and no database, so it is tested with a table."""

    def __init__(self, policy_number: Callable[[str], str | None], page_slack: int = 1):
        self._policy_number = policy_number  # document id -> "GG.1503"
        self._page_slack = page_slack  # a quote that runs over a page end is still right

    def judge(self, finding: Finding | None, label: Label) -> Outcome:
        if finding is None:
            return Outcome.UNASSESSED
        gap = _CAUTION[finding.verdict] - _CAUTION[label.verdict]
        if gap:
            return Outcome.TOO_GENEROUS if gap > 0 else Outcome.TOO_STRICT
        return Outcome.OTHER_PLACE if self._quotes_elsewhere(finding, label) else Outcome.AGREE

    def _quotes_elsewhere(self, finding: Finding, label: Label) -> bool:
        """True if any evidence quote is from a place the labeller did not accept."""
        quoted = (claim.evidence for claim in finding.claims if claim.evidence)
        return any(not self._accepted(citation, label) for citation in quoted)

    def _accepted(self, citation: Citation, label: Label) -> bool:
        number = self._policy_number(citation.document_id)
        return any(number == policy and abs(citation.page - page) <= self._page_slack for policy, page in label.places)


@dataclass(frozen=True)
class Score:
    outcomes: Mapping[str, Outcome]  # question -> outcome

    def count(self, outcome: Outcome) -> int:
        return sum(1 for found in self.outcomes.values() if found is outcome)

    def questions(self, outcome: Outcome) -> list[str]:
        return sorted((q for q, found in self.outcomes.items() if found is outcome), key=_natural)

    @property
    def agreement(self) -> float:
        return self.count(Outcome.AGREE) / len(self.outcomes) if self.outcomes else 0.0

    def fixed_since(self, earlier: Score) -> list[str]:
        wrong_before = (q for q in self.questions(Outcome.AGREE) if earlier.outcomes.get(q, Outcome.AGREE) is not Outcome.AGREE)
        return list(wrong_before)

    def broken_since(self, earlier: Score) -> list[str]:
        right_before = (q for q, found in self.outcomes.items() if found is not Outcome.AGREE and earlier.outcomes.get(q) is Outcome.AGREE)
        return sorted(right_before, key=_natural)


@dataclass(frozen=True)
class Consistency:
    """The same set, assessed several times with nothing changed.

    A question is steady when every run gave it the same result. The spread between the best
    and the worst run is the noise: a change that gains less than that has shown nothing.
    """

    scores: tuple[Score, ...]

    @property
    def unsteady(self) -> dict[str, tuple[Outcome, ...]]:
        """Each question whose result differed between runs, with what it got in each."""
        results = {q: tuple(score.outcomes[q] for score in self.scores) for q in self.scores[0].outcomes}
        return {q: got for q, got in sorted(results.items(), key=lambda item: _natural(item[0])) if len(set(got)) > 1}

    @property
    def steady(self) -> dict[Outcome, int]:
        """How many questions got the same result every time, by that result."""
        changed = self.unsteady
        same = [found for q, found in self.scores[0].outcomes.items() if q not in changed]
        return {outcome: same.count(outcome) for outcome in Outcome if outcome in same}

    @property
    def steadiness(self) -> float:
        questions = len(self.scores[0].outcomes)
        return 1 - len(self.unsteady) / questions if questions else 1.0

    @property
    def noise(self) -> int:
        """Questions between the best and the worst run's agreement."""
        agreeing = [score.count(Outcome.AGREE) for score in self.scores]
        return max(agreeing) - min(agreeing)


def _natural(question: str) -> tuple[int, str]:
    """Q2 before Q10."""
    digits = re.search(r"\d+", question)
    return (int(digits.group()) if digits else 0, question)


class History:
    """Every run, appended. The last run of a set is what the next one is compared with."""

    def __init__(self, folder: Path, context: Mapping[str, str]):
        self._folder = folder
        self._context = dict(context)  # what produced the run: commit, prompts, model, pinned policies

    def record(self, split: Split, score: Score, why: str) -> None:
        runs = self._folder / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        when = datetime.now(UTC)
        (runs / f"{when:%Y%m%dT%H%M%S%f}-{split}.json").write_text(json.dumps(score.outcomes, indent=1))
        row = {
            "when": when.isoformat(timespec="seconds"),
            "split": split,
            "questions": len(score.outcomes),
            **{outcome.value: score.count(outcome) for outcome in Outcome},
            "why": why,
            **self._context,
        }
        log = self._folder / "history.csv"
        new = not log.exists()
        with log.open("a", newline="") as file:
            sheet = csv.DictWriter(file, fieldnames=list(row))
            if new:
                sheet.writeheader()
            sheet.writerow(row)

    def last(self, split: Split) -> Score | None:
        runs = sorted((self._folder / "runs").glob(f"*-{split}.json"))
        if not runs:
            return None
        return Score({q: Outcome(found) for q, found in json.loads(runs[-1].read_text()).items()})

    def looks(self, split: Split) -> int:
        """How many times a set has been run. Each look at the sealed set leaks a little."""
        return len(list((self._folder / "runs").glob(f"*-{split}.json")))


class Answers:
    """The answers an evaluation scores: a stored one when this same set-up produced it, otherwise a fresh one.

    A finding records what produced it: the model, the prompts, the search, the pinned revisions,
    the reviewers. Scoring a stored answer under a different set-up would credit old work to new code,
    so anything that does not match is assessed now. `fresh` assesses everything.
    """

    def __init__(self, assess: Callable[[Requirement], Finding], produced_by: str, stored: Callable[[str], Finding | None], fresh: bool = False):
        self._assess = assess
        self._produced_by = produced_by
        self._stored = stored
        self._fresh = fresh
        self.reused: list[str] = []  # questions answered from the store
        self.assessed: list[str] = []  # questions assessed now

    def __call__(self, requirement: Requirement) -> Finding:
        stored = None if self._fresh else self._stored(requirement.id)
        if stored and stored.produced_by == self._produced_by:
            self.reused.append(requirement.label)
            return stored
        self.assessed.append(requirement.label)
        return self._assess(requirement)


class Evaluation:
    """Assesses one set afresh and scores it."""

    def __init__(self, assess: Callable[[Requirement], Finding], judge: Judge, history: History):
        self._assess = assess
        self._judge = judge
        self._history = history

    def run(self, requirements: Iterable[Requirement], labels: Labels, split: Split, why: str = "") -> Score:
        wanted = labels.of(split)
        asked = {r.label: r for r in requirements if r.label in wanted}
        if unknown := sorted(wanted.keys() - asked.keys(), key=_natural):
            raise LabelError(f"the answer key names questions the form does not have: {', '.join(unknown)}")
        score = Score({q: self._judge.judge(self._attempt(asked[q]), label) for q, label in wanted.items()})
        self._history.record(split, score, why)
        return score

    def _attempt(self, requirement: Requirement) -> Finding | None:
        """One failed question must not stop the run, and must never pass as an answer."""
        try:
            return self._assess(requirement)
        except Exception as error:
            errors.report(log, f"could not assess {requirement.label or requirement.id}", error)
            return None


def report_consistency(split: Split, consistency: Consistency) -> str:
    """What to print after several identical runs. Question names are shown for the tune set only."""
    scores, changed = consistency.scores, consistency.unsteady
    questions = len(scores[0].outcomes)
    agreeing = [score.count(Outcome.AGREE) for score in scores]
    said = lambda outcome: outcome.value.replace("_", " ")  # noqa: E731
    lines = [
        f"{split} · {questions} questions · {len(scores)} identical runs",
        "agree per run: " + "  ".join(str(count) for count in agreeing) + f"   (mean {sum(agreeing) / len(agreeing):.1f}, {sum(agreeing) / len(agreeing) / questions:.0%})",
        f"steady: {questions - len(changed)} of {questions} questions got the same result every time ({consistency.steadiness:.0%})",
        "  " + "   ".join(f"always {said(outcome)} {count}" for outcome, count in consistency.steady.items()),
        f"unsteady: {len(changed)}",
    ]
    if split is Split.TUNE:
        lines += [f"  {q}: {' / '.join(said(found) for found in got)}" for q, got in changed.items()]
    lines.append(f"noise: {consistency.noise} question{'' if consistency.noise == 1 else 's'} between the best and worst run. A change must gain more than that to count.")
    return "\n".join(lines)


def report(split: Split, score: Score, before: Score | None, looks: int, unlabelled: int = 0) -> str:
    """What to print after a run. The sealed set shows totals only, so nobody tunes on it by accident."""
    sealed = split is Split.SEALED
    counts = "   ".join(f"{outcome.value.replace('_', ' ')} {score.count(outcome)}" for outcome in Outcome)
    lines = [f"{split} · {len(score.outcomes)} questions · agreement {score.agreement:.0%}", counts]
    if before is not None:
        fixed, broken = score.fixed_since(before), score.broken_since(before)
        show = (lambda names: str(len(names))) if sealed else (lambda names: " ".join(names) or "none")
        lines.append(f"since the last run:  fixed {show(fixed)}   broken {show(broken)}")
    if sealed:
        lines.append(f"The sealed set has now been run {looks} time{'' if looks == 1 else 's'}. Details are saved, not shown.")
    else:
        for outcome in (Outcome.TOO_GENEROUS, Outcome.TOO_STRICT, Outcome.OTHER_PLACE, Outcome.UNASSESSED):
            if names := score.questions(outcome):
                lines.append(f"{outcome.value.replace('_', ' ')}:  {' '.join(names)}")
    if unlabelled:
        lines.append(f"{unlabelled} question{'' if unlabelled == 1 else 's'} in the answer key have no verdict yet and were left out.")
    return "\n".join(lines)
