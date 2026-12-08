"""The numbers for one run of a form. No answer key is needed.

`summarise` is pure: it counts what the findings say and checks every proven quote against
its page again. `Runs` keeps each run's verdicts, so the next run can say what changed.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from readily.core.verify import QuoteVerifier
from readily.domain import Finding, Verdict

NAMES = {
    Verdict.MET: "evidence found",
    Verdict.PARTIAL: "partly found",
    Verdict.NOT_FOUND: "not found",
    Verdict.CONFLICT: "conflict",
}


@dataclass(frozen=True)
class Summary:
    questions: int
    failed: int  # the tool could not assess these; they are not counted as answers
    verdicts: Mapping[Verdict, int]
    claims: int
    proven: int
    claims_per_question: float  # median
    quotes: int
    quotes_found_again: int  # proven quotes located on their page a second time; should equal `quotes`
    sources: tuple[tuple[str, int], ...]  # (policy number, quotes taken from it), most used first
    term_questions: int
    closest: int = 0  # unproven claims that carry a closest sentence for a person to look at

    @property
    def assessed(self) -> int:
        return self.questions - self.failed


def summarise(
    findings: Mapping[str, Finding | None], verifier: QuoteVerifier, policy_number: Callable[[str], str]
) -> Summary:
    """`findings` maps each question to its finding, or to None where the tool failed."""
    done = [finding for finding in findings.values() if finding]
    claims = [claim for finding in done for claim in finding.claims]
    quotes = [citation for claim in claims for citation in (claim.evidence, claim.conflict) if citation]
    sources = Counter(policy_number(claim.evidence.document_id) for claim in claims if claim.evidence)
    return Summary(
        questions=len(findings),
        failed=len(findings) - len(done),
        verdicts={verdict: sum(f.verdict is verdict for f in done) for verdict in NAMES},
        claims=len(claims),
        proven=sum(1 for claim in claims if claim.evidence),
        claims_per_question=statistics.median(len(f.claims) for f in done) if done else 0,
        quotes=len(quotes),
        quotes_found_again=sum(1 for citation in quotes if verifier.locate(citation)),
        sources=tuple(sources.most_common()),
        term_questions=sum(len(f.term_questions) for f in done),
        closest=sum(1 for claim in claims if claim.closest),
    )


def render(summary: Summary, title: str, changed: list[str] | None = None, since: str = "") -> str:
    def share(part: int, whole: int) -> str:
        return f"{part / whole:.0%}" if whole else "n/a"

    lines = [title, f"questions {summary.questions}   assessed {summary.assessed}   could not assess {summary.failed}", ""]
    for verdict, name in NAMES.items():
        count = summary.verdicts[verdict]
        lines.append(f"  {name:<15}{count:>4}  {share(count, summary.assessed):>4}")
    lines += [
        "",
        f"claims {summary.claims}   proven {summary.proven} ({share(summary.proven, summary.claims)})"
        f"   median per question {summary.claims_per_question:g}",
        f"quotes {summary.quotes}   found again on their page {summary.quotes_found_again}"
        f" ({share(summary.quotes_found_again, summary.quotes)})",
        "evidence comes from: " + ("   ".join(f"{number} {count}" for number, count in summary.sources[:6]) or "nothing yet"),
        f"term questions raised {summary.term_questions}",
    ]
    if summary.closest:
        lines.append(f"unproven claims with a closest sentence to look at {summary.closest}")
    if changed is not None:
        lines += ["", f"since the last run{since}: " + ("no answer changed" if not changed else f"{len(changed)} changed")]
        lines += [f"  {line}" for line in changed]
    return "\n".join(lines)


class Runs:
    """Each run's verdicts, kept so the next run can be compared with it."""

    def __init__(self, folder: Path):
        self._folder = folder

    def save(self, verdicts: Mapping[str, Verdict | None], note: str = "") -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        when = datetime.now(UTC)
        body = {"when": when.isoformat(timespec="seconds"), "note": note, "verdicts": verdicts}
        (self._folder / f"{when:%Y%m%dT%H%M%S%f}.json").write_text(json.dumps(body, indent=1))

    def last(self) -> tuple[dict[str, Verdict | None], str] | None:
        """The previous run's verdicts, and a few words saying which run it was."""
        files = sorted(self._folder.glob("*.json"))
        if not files:
            return None
        body = json.loads(files[-1].read_text())
        verdicts = {q: Verdict(v) if v else None for q, v in body["verdicts"].items()}
        return verdicts, f" ({body['when'][:16].replace('T', ' ')}{', ' + body['note'] if body['note'] else ''})"


def changes(now: Mapping[str, Verdict | None], before: Mapping[str, Verdict | None]) -> list[str]:
    """One line per question whose answer differs from the run before."""

    def name(verdict: Verdict | None) -> str:
        return NAMES[verdict] if verdict else "could not assess"

    return [f"{q}: {name(before[q])} → {name(now[q])}" for q in now if q in before and before[q] != now[q]]
