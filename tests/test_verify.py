from readily.core.verify import QuoteVerifier, find_ignoring_layout
from readily.domain import Citation, Document

PAGE = "Policies regard ing APL 25 -008 state that\nthe plan shall respond to retro-\nspective requests within 14 days."


def test_finds_a_quote_whose_words_were_split_by_extraction():
    assert find_ignoring_layout("Policies regarding APL 25-008 state", PAGE) == "Policies regard ing APL 25 -008 state"


def test_finds_a_quote_across_a_line_break_and_returns_the_page_wording():
    found = find_ignoring_layout("state that the plan shall respond", PAGE)
    assert found == "state that\nthe plan shall respond"


def test_ignores_case_and_curly_quotes():
    assert find_ignoring_layout("THE PLAN’S “COVERED” SERVICES", "all of the plan's \"covered\" services apply")


def test_rejects_a_quote_altered_by_one_word():
    assert find_ignoring_layout("the plan shall respond within 30 days", PAGE.replace("retro-\nspective requests ", "")) is None


def test_rejects_a_quote_that_is_absent():
    assert find_ignoring_layout("members are notified in writing of every decision", PAGE) is None


def test_rejects_a_quote_too_short_to_prove_anything():
    assert find_ignoring_layout("the plan", PAGE) is None


def verifier(*pages: str) -> QuoteVerifier:
    document = Document("doc", "doc.pdf", pages)
    return QuoteVerifier({"doc": document}.get)


def test_corrects_a_page_number_that_is_one_off():
    found = verifier("nothing relevant here", "the plan shall respond within 14 days").locate(
        Citation("doc", 1, "plan shall respond within 14 days")
    )
    assert found == Citation("doc", 2, "plan shall respond within 14 days")


def test_does_not_search_pages_further_away():
    pages = ("the plan shall respond within 14 days", "x", "y")
    assert verifier(*pages).locate(Citation("doc", 3, "plan shall respond within 14 days")) is None


def test_unknown_document_and_missing_citation_prove_nothing():
    assert verifier("text").locate(Citation("other", 1, "plan shall respond within 14 days")) is None
    assert verifier("text").locate(None) is None


def test_keep_real_drops_invented_quotes():
    real = Citation("doc", 1, "the plan shall respond within 14 days")
    invented = Citation("doc", 1, "the plan shall respond within 5 business days")
    assert verifier("the plan shall respond within 14 days").keep_real([real, invented]) == (real,)
