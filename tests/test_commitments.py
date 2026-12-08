"""A policy read into its commitments: sentences, one by one, exactly as written. No model."""

from datetime import date
from pathlib import Path

import pytest
from conftest import policy

from readily.core.commitments import binds, changed, commitments_of, quoted_by, relied_on
from readily.core.ingest import POLICY_SECTIONS, Sectioner
from readily.core.search import KeywordRetriever, SentenceRetriever
from readily.core.verify import squash
from readily.domain import Binds, Citation, Claim, Finding, Verdict

NOTICES = """Policy: MM.1000
Title: Notices

II. POLICY

A. The plan shall send written notification to the Member within three (3) business days of a denial.

B. A Member may ask for the notice in another language at any time they choose to.

C. A change of address is not considered a new enrolment for the purposes of this policy.

IX. GLOSSARY

Notice: a letter the plan shall never be judged by, since a glossary commits to nothing.
"""


def test_how_a_sentence_binds_is_read_from_its_own_words():
    assert binds("The plan shall respond within 24 hours.") is Binds.MUST
    assert binds("The Provider may not bill the Member.") is Binds.MUST  # a duty, though it says "may"
    assert binds("Health Networks are responsible for payment.") is Binds.MUST
    assert binds("A Member may elect hospice care.") is Binds.MAY
    assert binds("A change of provider is not considered a revocation.") is Binds.STATES


def test_a_policy_is_read_into_its_sentences_in_order_with_page_section_and_kind(store, library):
    document = policy("MM.1000", NOTICES)
    library.add(document)
    listed = store.commitments_of(document.id)
    assert [(c.binds, c.measured, c.section, c.page) for c in listed] == [
        (Binds.MUST, True, "POLICY", 1),
        (Binds.MAY, False, "POLICY", 1),
        (Binds.STATES, False, "POLICY", 1),
    ]  # the glossary is not searched, so it gives no commitment
    assert listed[0].text.startswith("The plan shall send written notification") and listed[0].id != listed[1].id
    assert listed == commitments_of(Sectioner(keep=POLICY_SECTIONS).passages(document))
    assert store.commitment_counts() == {document.id: 3} and library.fill_commitments() == 0


def test_a_retired_revision_loses_its_commitments_and_the_change_is_by_the_sentence(store, library):
    old = policy("MM.1000", NOTICES)
    library.add(old)
    before = store.commitments_of(old.id)
    new = policy("MM.1000", NOTICES.replace("three (3) business days", "five (5) business days").replace("C. A change of address", "C. A change of name"), revised=date(2025, 1, 1))
    library.add(new)
    assert store.commitments_of(old.id) == [] and len(store.commitments_of(new.id)) == 3
    removed, added = changed(before, store.commitments_of(new.id))
    assert [c.text[:24] for c in removed] == ["The plan shall send writ", "A change of address is n"]
    assert [c.text[:24] for c in added] == ["The plan shall send writ", "A change of name is not "]
    assert [d.id for d in store.revisions("MM.1000")] == [new.id, old.id]


def test_a_quote_rests_on_the_sentence_it_lies_in_whatever_its_layout(store, library):
    document = policy("MM.1000", NOTICES)
    library.add(document)
    listed = store.commitments_of(document.id)
    part = Citation(document.id, 1, "written notification to the Member within\nthree (3) business days")
    assert quoted_by(listed, part) == [listed[0]] and quoted_by(listed, None) == []
    assert quoted_by(listed, Citation("another-policy", 1, part.quote)) == []
    finding = Finding("q1", Verdict.PARTIAL, (Claim("Notice within three days", part), Claim("In writing", None)), "")
    store.save_finding(finding, library.state())
    assert relied_on(listed, store.findings_citing(document.id)) == {listed[0].id: [finding]}
    assert store.findings_citing("another-policy") == []


def test_search_by_the_sentence_finds_a_word_form_that_passage_search_misses(store, library):
    document = policy("MM.1000", NOTICES)
    library.add(document)
    plain = KeywordRetriever(store)
    assert plain.search("notifications", 4) == []  # the policy says "notification"
    found = SentenceRetriever(plain, store).search("notifications", 4)
    assert [p.document_id for p in found] == [document.id] and "written notification" in found[0].text


REAL = Path("data/labels/hospice.csv")


@pytest.mark.skipif(not (REAL.exists() and Path("readily.sqlite").exists()), reason="the sample files are not in the repository")
def test_on_the_real_library_every_accepted_quote_sits_in_a_commitment():
    import csv

    from readily.infra.store import Store

    real = Store("readily.sqlite")
    sectioner, cache, outside = Sectioner(keep=POLICY_SECTIONS), {}, []
    for row in csv.DictReader(REAL.open(newline="", encoding="utf-8-sig")):
        if row["verdict"] in ("met", "partial") and row.get("quote") and row.get("policy"):
            document = real.current_revision(row["policy"])
            listed = cache.setdefault(document.id, [squash(c.text) for c in commitments_of(sectioner.passages(document))])
            quote = squash(row["quote"])
            if not any(quote in text or text in quote for text in listed):
                outside.append(row["question"])
    assert outside == []
