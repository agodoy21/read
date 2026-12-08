# Design and development

[Back to the README](../README.md)

How the code is put together, the rules it keeps, what happens when something fails, and how it is tested and checked.

- [Stack](#stack)
- [How a finding is made](#how-a-finding-is-made)
- [Interfaces and layout](#interfaces-and-layout)
- [Rules the code keeps](#rules-the-code-keeps)
- [When something fails](#when-something-fails)
- [Identity by content](#identity-by-content)
- [Testing](#testing)
- [Checks before a commit, and on GitHub](#checks-before-a-commit-and-on-github)

## Stack

| Part | Choice | Why |
|---|---|---|
| Language | Python 3.12, with `uv` | One lock file for the laptop, the checks and the server |
| Storage | SQLite, one file, with its own full-text search | No service to run, and the exact page text is kept for proof |
| Web | FastAPI, pages rendered on the server, one stylesheet | No front-end project and no build step |
| Models | A writing model behind `LanguageModel`; an optional decision model behind `DecisionModel` | The vendor is one file each, and every rule is tested with a fake |
| Checks | `ruff`, `pre-commit`, GitHub Actions | The same checks before a commit and on `main` |

## How a finding is made

1. **Requirements.** A form is parsed in code, one requirement per question. A Guide is read section by section by the model, and every section must come back with its obligations or with a reason it has none.
2. **Claims.** A requirement is split into the separate points a policy would have to state. A compound question is met only if every point is.
3. **Search.** Each claim is searched for in its own right, across the current revision of every policy that applies to Medi-Cal. Only the PURPOSE, POLICY and PROCEDURE sections are searched; a glossary mentions a topic without committing to anything.

   **Pinned policies.** The analyst can name the policy she expects the answers in. A pinned policy is read in full for every question, ahead of what search finds elsewhere, so a sentence two pages on, or one written in different words, is still in front of the model. The tool suggests the policy most questions point at, by plain search.
4. **Quotes.** The model may offer one quote per claim, and one conflicting quote.
5. **Proof.** Code looks for each quote on the cited page, ignoring the line breaks and split words that PDF extraction leaves behind. A quote that is not there is discarded.
6. **Verdict.** Counting, not opinion:

   | Proven claims | Verdict | Shown as |
   |---|---|---|
   | All | `met` | Evidence found |
   | Some | `partial` | Partly found |
   | None | `not_found` | Not found |
   | Any proven conflict | `conflict` | Conflict |

7. **Decision.** The analyst accepts or changes each row, with a note. Decisions are appended, never overwritten.

Code can lower a verdict. It can never raise one.

## Interfaces and layout

Plain classes with one job each. Three interfaces carry all the flexibility; there are no base classes, registries or frameworks.

| Interface | Why it exists |
|---|---|
| `LanguageModel` | Keeps the vendor in one file, and lets everything else be tested with a fake |
| `RequirementSource` | How an input type is added. Two exist: the form parser and the Guide extractor |
| `Retriever` | How search improves without touching the assessor |

```
readily/
  __main__.py     three lines: `python -m readily` starts the command line
  cli/            the command line. A handler reads its arguments, calls one function and prints
    common.py     the options commands share (--pin, --decide) and how progress is shown
    library.py    load, search, commitments, tag, demo, serve
    reviews.py    form, check, stats, guide, guide-tags
    measuring.py  labels, evaluate, trial, calibrate, judge
  config.py       which models the app uses, how many questions run at once, where files live, and the keys: the one place to change them
  wiring.py       where the objects are put together, for the commands and the web pages alike
  domain.py       the data every part shares: Document, Passage, Citation, Requirement, Claim, Finding, Decision, Verdict, Commitment
  demo.py         an invented library and review
  errors.py       ReadilyError, the parent of every failure the tool expects, and `report`: the one way a failure is logged
  logs.py         logging, set up once
  prompts/        the words sent to the models, as files

  core/           the rules: from a policy PDF and a form to a proven finding. No vendor, no SQL, no HTTP
    ingest.py     PdfLoader (file or bytes to Document), Sectioner (Document to Passages)
    library.py    which revision of each policy is current
    search.py     KeywordRetriever (full-text search), SentenceRetriever (by the sentence; off unless switched on), PinnedPolicies and Glossary
    sources.py    QuestionnaireParser, GuideExtractor, and the check for uncovered "must" sentences
    screen.py     FormScreen and GuideScreen: is an upload the kind of document it was dropped as? Code only
    commitments.py  a policy read into its sentences; what rests on each; what a revision removed and added
    guides.py     Shelf (which Guides are on file, and whether a new file replaces one), Ledger, and the trace from a form question to a Guide page
    verify.py     QuoteVerifier: proves a quote is on its page. No model
    assess.py     Assessor: one requirement to one Finding
    answers.py    Answer: one requirement with what the tool found and what she decided. The words for each verdict
    summary.py    what a review comes to: her decisions, what stands out in them, what is left
    leads.py      where to look by hand: the searches worth trying first for one row, built with no model
    gaps.py       what her decisions ask of the policy owners: the gap list, its summary by policy, the warning about an older letter
    review.py     ComplianceReview: reuses decided findings when that is safe. assess_all: the one way many requirements are assessed
    decide.py     the DecisionModel interface and its uses: ClaimScorer, RankedRetriever, SecondLook, ConflictProbe
    tags.py       SentenceTagger and Guide sentence rating
    model.py      the LanguageModel interface

  infra/          what touches the outside world. One file per outside thing
    store.py      SQLite. The only file with SQL; safe to share between threads
    claude.py     ClaudeModel: the writing model, through the Anthropic API
    jev.py        JevModel: the decision model, through TypeSafe's API
    codec.py      data classes to and from JSON, and the JSON Schema a model reply must fit

  measure/        how the tool is scored. Nothing in the product imports it
    evaluate.py   Labels, Judge, Score, History, Evaluation, Consistency: measures the tool against an answer key
    judge.py      ModelJudge and DecisionJudge: second readers for answers with no label
    stats.py      the numbers for one run of a form
    trial.py      Trial, Trials, run_trial: a set-up run over a whole form, kept in its own folder, and compared
    calibrate.py  rates accepted sentences against random ones and fits the decision model's cut-offs

  web/            the pages. Each kind of page is a module of plain route functions; none keeps state of its own
    app.py        create_app: puts the modules below together. Nothing in it is a page
    services.py   what every route needs, made once: the store, the library, the shelf, the runs. A route asks for it as `at: At`
    home.py       the home page, and the small addresses pages and the host ask: /healthz, /changes, /activity
    reviews.py    a questionnaire or a Guide checked against the policies: the list, starting one, the rows, a decision, the export
    guides.py     Guides, letters and obligations
    policies.py   the policy library as a list, and adding to it
    commitments.py  one policy sentence by sentence, and the search across all of them
    documents.py  a page, a whole document, or its PDF
    runs.py       Row, and Runs: reviews assessed in the background
    readings.py   Readings: Guides read in the background
    activity.py   work under way in one place, which every page learns about from one address
    remembered.py  a counted view, kept until the database changes
    errors.py     the page for what is not there, and the last stop for a fault: logged once, shown as a reference
    templates/    the pages. They hold no script of their own
    static/       one stylesheet, the logo, and the scripts as modules: page.js (every page), tray.js (work under way), review.js, finder.js, home.js

tests/            unit tests for all of the above, on fakes; they prove the rules, not the judgement
docs/             the command line, measuring, design, the web pages in detail, deploying
render.yaml       the deployment: one web service and a disk
```

The folders depend one way. `core` knows `domain`, `prompts` and the store, and reaches the models only through its two interfaces. `infra` implements those interfaces. `measure` and `web` sit on top of `core`, and only `wiring.py` and `__main__.py` know every part.

## Rules the code keeps

- **The model never names a verdict.** It offers quotes; code proves them and counts.
- **A quote not on the page is discarded.** A claim the model skips is unproven.
- **Nothing is skipped silently.** A Guide section returns obligations or a reason. Every "must", "shall" or "required" sentence must fall inside an extracted obligation or appear on an "unclaimed" list, and that check uses no model.
- **Never cite a retired policy.** A policy number names the policy; the file hash names one revision. Only the latest revision is searched, and old ones are kept so past citations still open. A pin names a policy by number, so it follows the policy to its current revision.
- **Her evidence is held to the same rule.** A sentence she offers with a decision is looked for on the page by the same code that checks a model's quote. Only a sentence found there is stored as a citation.
- **Decisions are history.** Each one is appended. A decided row is reused only while the requirement text is unchanged and every revision it cites is still current; a decided "not found" is reused only while the whole library is unchanged.
- **Findings say what produced them:** the model's name and a hash of the prompt files.

## When something fails

There are two kinds of failure, and the code treats them differently in one place (`readily/errors.py`).

| Kind | Examples | What happens |
|---|---|---|
| Expected: a `ReadilyError` | The model is rate limited, the key has reached its limit, an upload is not a form, the answer key has a bad line | Its message is written for the person using the tool, and is shown as it is. One line in the log |
| A fault in the tool | Anything else | Logged in full, with where it came from. She sees a short reference, never the insides |

A failure is caught only where one of them must not stop the rest, and each of those places calls `report`:

| Where | What one failure costs |
|---|---|
| One row of a review (`assess_all`) | That row says "could not assess". The others go on |
| One passage of a Guide | That passage is listed under "read these yourself" and is read again on the next Read |
| One file among uploaded policies | That file is skipped and named in the note |
| A whole run or reading in the background | It ends, and the reason is shown beside the Run or Read button |
| A page (`web/errors.py`) | A plain page with a reference. The app stays up |
| A command (`cli/__init__.py`) | One plain line and a failing exit code. A fault in the tool keeps its traceback |

Both model clients turn everything their vendor can raise into a `ModelError` or a `DecisionError`, so no vendor's error type reaches the rules. Logging is set up once (`readily/logs.py`): standard error, one line each, `READILY_LOG=DEBUG` to see every model call with its time.

## Identity by content

Documents and requirements are identified by content hashes. "Has this changed?" is an equality check, an unchanged file is never reprocessed, and comparing two versions of a Guide is a set difference.

## Testing

```bash
uv run pytest
```

213 tests pass; three of them run on the real files and are skipped when `data/` is absent. No test calls a real model: the model sits behind an interface and a fake stands in.

The tests that matter most:

| Area | What is pinned |
|---|---|
| Quote verifier | Split words, line breaks, quote marks, a page off by one, an absent quote, a quote altered by one word |
| Verdict | All, some and no claims proven, with and without a conflict |
| Assessor | A model that invents a quote loses that claim and the verdict drops |
| Library | New, unchanged, newer and older revisions; no passage from a superseded revision is ever returned |
| Reuse | Unchanged, cited policy revised, library grown |
| Web pages | A failed row shows as "Could not assess"; decisions are kept as history; the gap list never answers for an undecided row |
| Guides | A new file is new, held, or looks like one on file; a replaced edition leaves the list; new-since is decided by the sentence alone; the ledger's piles sum to the passages; a Guide is never listed as a review; she chooses how much to check |
| Upload | A file that is not a form is refused with its reason and nothing is kept; the same form twice is one review; several rows run at once and one failure stops none |

## Checks before a commit, and on GitHub

```bash
uv run pre-commit install     # once, after cloning
```

From then on every commit is checked, and every push runs the tests first. The same checks run on GitHub for each push to `main` and each pull request into it (`.github/workflows/checks.yml`), so nothing reaches `main` unchecked.

| Check | What it guards |
|---|---|
| `ruff check` | Likely bugs, unused code, import order, outdated syntax. The rules are in `pyproject.toml` |
| `ruff format` | One layout for all the code, so a diff shows what changed and nothing else |
| No model keys | A key pasted anywhere but `.env` stops the commit |
| No large files, no private keys | Sample PDFs and databases stay out of the repository |
| Whitespace, YAML, TOML, merge marks | The small things that break a build |
| Tests, before a push | The whole suite. It calls no model and takes a few seconds |

Prompts are left out of the whitespace fixes on purpose: a prompt's bytes are its version.
