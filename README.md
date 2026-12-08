# Readily Module

A requirement checker for compliance analysts at Medi-Cal managed care plans.

Give it a regulator's Submission Review Form, and it checks every question against the plan's policies (P&Ps). For each question it shows where the policies answer it, with the exact quote and the page, or says plainly that nothing was found. The analyst decides every row.

It is built for someone who would rather be slow than wrong: **the tool never states compliance, and it never shows a quote that code has not found on the page it cites.**

| | |
|---|---|
| Status | Working prototype. The form check runs end to end from the command line and the web pages. Guide extraction runs from the command line |
| Stack | Python 3.12, `uv`, SQLite, FastAPI with server-rendered pages. No front-end build |
| Model | One language model behind a single interface, used to split requirements and to propose quotes. It never names a verdict |
| Tests | 194, none of which calls a real model |

---

## Contents

- [The problem](#the-problem)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Using your own files](#using-your-own-files)
- [The web pages](#the-web-pages)
- [Commands](#commands)
- [Trials](#trials)
- [Deploying](#deploying)
- [Design](#design)
- [Testing](#testing)
- [Measuring it](#measuring-it)
- [The decision model](#the-decision-model)
- [Results so far](#results-so-far)
- [Known limits](#known-limits)
- [What comes next](#what-comes-next)
- [Data, secrets and brand](#data-secrets-and-brand)

---

## The problem

An analyst receives a form of 60 to 200 questions such as *"Does your P&P state that you will respond to retrospective requests within 14 days?"* She has to find the passage in roughly 300 policy documents that proves it, copy the quote and cite the page. It takes days, because:

- The regulator's words and the policy's words differ ("retrospective request" against "post-service review").
- The answer may sit in a different policy than expected.
- A sentence two pages later may contradict the one she found.
- A wrong answer becomes a regulatory finding.

Regulators also publish long Policy Guides written as narrative. Every obligation buried in them has to be pulled out and checked against the policies before the form ever arrives.

Both jobs are the same job: **a requirement that needs a quote and a page.** One engine serves both.

## How it works

```mermaid
flowchart LR
    A[Form or Guide] --> B[Requirements]
    B --> C[Claims<br/>one checkable point each]
    C --> D[Search current<br/>policy revisions]
    D --> E[Model offers a quote<br/>per claim]
    E --> F{Quote found on<br/>the cited page?}
    F -- yes --> G[Claim proven]
    F -- no --> H[Quote discarded]
    G --> I[Verdict by counting]
    H --> I
    I --> J[Analyst accepts<br/>or changes]
```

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

## Quick start

Requires [uv](https://docs.astral.sh/uv/). No files and no model key are needed for this.

```bash
uv sync
```

```bash
uv run python -m readily demo
```

```bash
uv run python -m readily serve
```

Open <http://127.0.0.1:8787>. The demo adds two invented policies and a five-question review: one row of each verdict, and one left unassessed.

## Using your own files

**1. Add a model key.** Copy `.env.example` to `.env` and fill it in. `.env` is never committed. `ANTHROPIC_API_KEY` is required. `TYPESAFE_API_KEY` is optional and switches the [decision model](#the-decision-model) to Jev.

```bash
cp .env.example .env
```

**2. Load the policies.** Point it at a folder of policy PDFs, or use *Add or update policies* in the web pages.

```bash
uv run python -m readily load data/policies
```

A policy is recognised by its header (number, title, revised date, the programs it applies to). Loading a revised policy replaces the old revision in search and keeps the old one on record.

**3. Check a form.** Drop it on the Home page, or:

```bash
uv run python -m readily check "data/forms/Regulatory Questionnaire.pdf" --only Q1,Q2,Q3 --pin GG.1503
```

Without `--only`, every question runs. `--pin` reads those policies in full for every question; on the web pages the same choice is one question asked before the run starts. Expect about 11 seconds a question without a pin, and more with one, since the whole policy is sent each time.

> If your shell sets `ANTHROPIC_BASE_URL`, API calls are redirected. Unset it before running.

## The web pages

Eleven screens, rendered on the server.

| Screen | What it is for |
|---|---|
| **Home** | How the work fits together, the two tasks (review a Guide, review a questionnaire) with the newest few of each under way, and what is on file |
| **Questionnaires** | Every questionnaire on file with how far it has got: questions, checked, decided, left to decide |
| **Before a run** | What was read from the form (the count and the first questions), the policies to read in full, and how long the run should take |
| **Review** | Two parts that are never mixed. **Decide** holds the rows she has not decided, filtered by what the tool found. **Summary** holds the rows she has decided, filtered by what she decided. Either way, one row at a time: its claims, each quote with policy and page, the closest passages that were not accepted, and the decision buttons |
| **Guides** | The regulator's Guides and letters on file, with how many obligations fall on the plan and how many are still to write or update |
| **One policy** | The policy read into its commitments: its sentences, one by one, exactly as written, each marked must, may or states, with what rests on it ("Relied on by: Q14"). A revised policy says which sentences went and which answers rested on them. The page text is one click away |
| **Commitments** | A search across every policy: a few words in, sentences out, each with its policy and page. Her Ctrl-F, done once |
| **One Guide** | Every passage beside the obligations read from it, a line that accounts for every passage, search, and filters: on the plan, updated this edition, new since the last edition, with a number or deadline |
| **Obligations** | Everything the plan must do, from every Guide and letter, in one list. One line shows where it stands: evidence found, partly found, conflict, not found, not checked. A sentence two Guides share is listed once. A long list shows its first 500; a search or a standing brings up the others |
| **Export** | The gap list as CSV: what to write or update, one line per claim |
| **Policies** | The current revision of every policy, filterable, and each policy's pages with the sections that are searched |

**Work under way.** A review being assessed, a Guide being read and a file being uploaded are shown in one small tray at the bottom left of every page, so she can leave a run and still see it end. It lists several at once, opens on hover and folds to a mark and a number. A finished task says how it went: done, done with issues (how many rows or passages could not be done) or failed (with the reason), and stays until she dismisses it. The background work reports to one registry (`readily/web/activity.py`), and the pages ask one address, `/activity`, only while something is running.

**Counts that stay true.** No page is shown from a copy the browser kept: Back loads it again. The home page goes further and reloads its counts, in place, whenever anything is written, by her in another tab or by a run in the background. It asks one address, `/changes`, for a mark that moves on every write.

**A hundred Guides, a hundred questionnaires.** The home page lists the newest four of each and links to the rest. The counts on every page come from two queries and one pass over the readings, however many there are, and are kept until something is written (`readily/web/remembered.py`). Measured on a copy with 100 Guides of 145 pages, 100 questionnaires and 53,700 obligations: every page under half a second.

**Starting a review.** A dropped file is screened before anything is kept. The screen is code, not a model, and the first check that fails gives the reason shown beside the drop area:

| The file | She is told |
|---|---|
| Is over 25 MB | "This file is larger than 25 MB." |
| Is not a PDF, or will not open | "This is not a PDF." or "This PDF is damaged or password-protected." |
| Has no text | "This PDF has no text to read. It may be a scan." |
| Has a policy header | "This is policy GG.1503. Add it under Policies instead." |
| Asks fewer than three questions | "No questions found. Only Submission Review Forms are read here for now." |

A refused file is never written to disk. An accepted one opens a page that shows what was read, before any model is called. Dropping the same form again opens its review as it stands. The run then assesses four questions at a time (`review_workers` in `readily/config.py`), and a row that fails shows as "Could not assess" without stopping the others.

**Guides and letters.** This is the half of the job that comes first in the year: read what DHCS published, pull out every obligation, and flag what the policies lack before a questionnaire asks.

- A dropped file is screened like a form: a policy is sent to Policies, a form to Reviews, and a file in which almost nothing says must, shall or required is refused.
- The same bytes open the Guide already on file. The same title, or mostly the same sentences, raises one question: does it replace the one on file? A replaced edition is kept and leaves the list. That is all the versioning there is.
- Nothing is sent to a model until she presses Read. The page then keeps each passage beside what was read from it ("6 obligations", or "none" with the reason), and one line accounts for every passage and every sentence that says must, shall or required.
- **Check against policies** is the review page with the Guide's obligations on the plan as rows. She chooses how much to run first. The export sums her decisions by policy: to update, to fix, to write.
- A form question shows which Guide page it cites, what was read from that page and what she decided there. When the source is not on file, it says so. The earlier decision is shown, never copied.

Things it is careful about:

- A row that could not be assessed is shown as **Could not assess**, never as "not found".
- **Run** picks up only the rows that are still missing, so a stopped run loses nothing.
- **Open** shows the page text with the quote marked. Because the verifier returns the page's own wording, marking it needs no fuzzy matching.
- Undecided rows are exported as undecided, never as answers.
- A banner warns when the policy quoted most does not cite the regulatory letter the form is about.

Keys on the Review screen: `J` next, `K` previous, `A` accept.

## Commands

The tool has two kinds of user, and the commands fall into two groups. All take `--db <file>` (default `readily.sqlite`).

### For the analyst

| Command | Does | Needs the model |
|---|---|---|
| `serve [--host 127.0.0.1] [--port 8787] [--decide]` | Opens the web pages | Only to run a review |
| `load <folder>` | Adds a folder of policies to the library | No |
| `search "<words>"` | Searches current policies | No |
| `form <pdf>` | Lists the questions in a Submission Review Form | No |
| `check <pdf> [--only Q1,Q2] [--pin GG.1503] [--decide]` | Answers a form's questions from the policies | Yes |
| `guide <pdf> [--workers 4]` | Lists the obligations in a Policy Guide | Yes |
| `stats <pdf> [--pin …] [--decide]` | Runs a form, stores the answers for the web pages, and prints the numbers | For rows not yet assessed |
| `demo` | Adds an invented library and review | No |

### For the developer

Everything here is for one purpose: change the tool, and know whether the change helped.

| Command | Does |
|---|---|
| `trial run <name> [--pin …] [--decide] [--note "…"]` | Runs one set-up over the whole form, measures it, and keeps the run |
| `trial rerun <name>… \| --all` | Runs stored set-ups again with the code as it is now, and shows what changed |
| `trial list` | Every set-up with its latest numbers and the folder it is kept in |
| `trial show <name>` | One run's report and folder |
| `trial compare <before> <after>` | Two runs side by side: what was fixed, what broke, which answers changed |
| `labels <pdf> [--tune Q1,Q2]` | Writes a blank answer key for a form, as CSV |
| `calibrate <pdf> <key.csv>` | Rates the answer key's sentences against random ones and saves the cut-offs |
| `commitments` | Reads every loaded policy into its commitments afresh, one sentence at a time. About a second |
| `tag [--limit N]` | Tags every policy sentence once, and counts commitments the heading rule leaves out |
| `guide-tags <pdf>` | Rates every Guide sentence as an obligation, on whom, and how firm |
| `evaluate <pdf> <key.csv> [--runs 3] [--sealed] [--pin …] [--decide]` | Scores one set of questions; `--runs` reports how steady the answers are |
| `judge <pdf> <key.csv> [--tune] [--decide]` | A second reader checks stored answers that have no label |

## Trials

A **trial** is one set-up of the tool (which policies are pinned, which parts of the decision model are on) run over the whole form and measured. Each run is kept, so two set-ups, or the same set-up before and after a code change, can be put side by side.

```bash
uv run python -m readily trial run baseline --note "the tool as it is"
```

```bash
uv run python -m readily trial run pinned --pin GG.1503
```

```bash
uv run python -m readily trial run decide --pin GG.1503 --decide
```

```bash
uv run python -m readily trial list
```

```bash
uv run python -m readily trial compare baseline decide
```

After a code change, run every stored set-up again and see what moved:

```bash
uv run python -m readily trial rerun --all
```

One run does three things: it assesses every question afresh, scores the labelled questions against the answer key, and has a second reader check the unseen ones. It never touches a review's stored answers.

Where a run is kept:

```
data/trials/
  index.csv                    one line per run, with its numbers and its folder
  baseline/                    a set-up, by the name it was given
    20261208-101500/           one run of it
      setup.json               commit, prompts, models, pinned policies, parts switched on, cut-offs
      answers.json             every question's answer, with its claims and quotes
      scores.json              labelled questions against the key; unseen ones as the second reader saw them
      report.txt               the numbers, as printed
```

`baseline` means the latest run of that set-up; `baseline@20261208-101500` means that run. Every command that makes or shows a run ends by printing the folder it is kept in. `data/` is ignored by git, so runs stay on the machine that made them.

## Deploying

`render.yaml` is the whole deployment on Render: one web service and a 1 GB disk. Nothing else is needed.

| Part | How | Why |
|---|---|---|
| Build | Render's Python runtime, `uv sync --locked --no-dev` | The same lock file the checks use. No image to maintain |
| Start | `python -m readily serve --host 0.0.0.0 --port $PORT` | The same command as on a laptop, with two options |
| What is kept | `READILY_HOME=/var/readily`, on the disk | The database and `data/` survive every deploy and restart |
| Sign-in | None | Anyone with the service's address can read the policies and spend the model key. Keep the address private |
| The log | Standard error, one line each; `READILY_LOG` sets how much | Render collects it as it is. A fault shown to her carries a reference that finds it in the log |
| Health | `/healthz` | Open, says nothing about the data, and answers only if the database does |
| Deploys | After the `checks` workflow passes on `main` | A commit that fails its tests is never served |
| Keys | Typed into the dashboard once | No secret is in the repository |

To deploy:

1. Push `main`.
2. In the Render dashboard, in the workspace that should own it: **New**, **Blueprint**, pick this repository. Render asks for the two keys and shows what it will create and what it costs.
3. Open the service's address.
4. Put the library on the disk. Either add the policies from the **Policies** page, or copy what is already on a laptop and restart the service:

```bash
ssh srv-XXXX@ssh.oregon.render.com mkdir -p /var/readily/data
```

```bash
scp -s readily.sqlite srv-XXXX@ssh.oregon.render.com:/var/readily/readily.sqlite
```

```bash
scp -s -r data/policies data/guides data/forms srv-XXXX@ssh.oregon.render.com:/var/readily/data/
```

The address before the colon is the service's own; the dashboard shows it under **Connect**, **SSH**.

Three things to know. The service runs as one instance, because the database is one file and reviews run inside the web process. A deploy restarts it: a review that is running keeps its finished rows and is resumed with **Run**, and a Guide being read is read again. The disk is snapshotted by Render once a day.

## Design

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

  web/            the pages. Thin routes; objects are wired once
    app.py        the routes for reviews, policies and export
    guides.py     the routes for Guides, letters and obligations
    commitments.py  the routes for one policy and for the search across all of them
    remembered.py  a counted view, kept until the database changes
    activity.py   work under way in one place: every review being assessed and Guide being read, for the tray on every page
    errors.py     the page for what is not there, and the last stop for a fault: logged once, shown as a reference
    templates/    the pages
    static/       one stylesheet and the logo

tests/            unit tests for all of the above, on fakes; they prove the rules, not the judgement
render.yaml       the deployment: one web service and a disk
```

The folders depend one way. `core` knows `domain`, `prompts` and the store, and reaches the models only through its two interfaces. `infra` implements those interfaces. `measure` and `web` sit on top of `core`, and only `wiring.py` and `__main__.py` know every part.

### Rules the code keeps

- **The model never names a verdict.** It offers quotes; code proves them and counts.
- **A quote not on the page is discarded.** A claim the model skips is unproven.
- **Nothing is skipped silently.** A Guide section returns obligations or a reason. Every "must", "shall" or "required" sentence must fall inside an extracted obligation or appear on an "unclaimed" list, and that check uses no model.
- **Never cite a retired policy.** A policy number names the policy; the file hash names one revision. Only the latest revision is searched, and old ones are kept so past citations still open. A pin names a policy by number, so it follows the policy to its current revision.
- **Decisions are history.** Each one is appended. A decided row is reused only while the requirement text is unchanged and every revision it cites is still current; a decided "not found" is reused only while the whole library is unchanged.
- **Findings say what produced them:** the model's name and a hash of the prompt files.

### When something fails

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

### Identity by content

Documents and requirements are identified by content hashes. "Has this changed?" is an equality check, an unchanged file is never reprocessed, and comparing two versions of a Guide is a set difference.

## Testing

```bash
uv run pytest
```

194 tests pass; three of them run on the real files and are skipped when `data/` is absent. No test calls a real model: the model sits behind an interface and a fake stands in.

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

### Checks before a commit, and on GitHub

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

## Measuring it

Unit tests prove the rules. They cannot say whether the tool's judgement is good, or whether a change made it better. That is measured against answers a person has written down.

**The answer key** is one CSV, filled in by someone who knows the subject. One line per accepted place; a question with two valid places has two lines. It lives in `data/labels/`, which is ignored.

```csv
question,split,verdict,policy,page,note
Q3,tune,met,GG.1503,3,
Q19,tune,conflict,GG.1503,4,"allows seven days; the regulator says next business day"
Q41,sealed,not_found,,,
```

**Two sets, fixed in that file.** `tune` questions are read, argued about and fixed against. `sealed` questions are only counted: a sealed run prints totals, never which questions, and every sealed run is counted in the history.

**Four outcomes,** named for what they cost the analyst:

| Outcome | Meaning | Cost |
|---|---|---|
| Agree | Same verdict, and every quote is from a place the labeller accepts | None |
| Too generous | The tool claims more than the label | A regulatory finding. Must stay at zero |
| Too strict | The tool claims less than the label | A policy rewritten for nothing |
| Other place | Same verdict, but a quote from a place the key does not list | A person checks it, and extends the key if the place is valid |

Verdicts are ranked from most to least cautious (conflict, not found, partly found, evidence found). The tool above the label is too generous; below it, too strict.

```bash
uv run python -m readily labels "data/forms/Regulatory Questionnaire.pdf" --tune Q1,Q2,Q3 > data/labels/hospice.csv
```

```bash
uv run python -m readily evaluate "data/forms/Regulatory Questionnaire.pdf" data/labels/hospice.csv --why "baseline"
```

```bash
uv run python -m readily evaluate "data/forms/Regulatory Questionnaire.pdf" data/labels/hospice.csv --sealed --why "pin GG.1503" --pin GG.1503
```

Each run scores the stored answers (or assesses afresh with `--fresh` or `--runs`), never changes a review's findings or decisions, and is appended to `data/eval/history.csv` with the commit, prompt version, model, pinned policies and the reason given in `--why`. The next run is compared with it: what was fixed, what broke.

The working rules:

1. **Too generous never rises.** A change that adds one wrong "found" is reverted, whatever else it gains.
2. **One change at a time,** with its reason in `--why`.
3. **The sealed set decides.** The tune set is for finding ideas, not for proof.
4. **Know the noise first.** Run the tune set twice unchanged before tuning anything.
5. **Retire the sealed set after about five looks,** and label a new one.

No answer key exists yet for the sample form. Until one does, the figures below are a single reader's impression.

## The decision model

A decision model does not write. It is given a text and yes-or-no questions, and returns how likely each answer is yes. The tool uses one to look at single sentences and to know how close each is. It only **ranks** and **flags**: evidence is still a quote from the writing model that code finds on the page, and the verdict is still a count.

```
DecisionModel ──▶ ClaimScorer ──▶ RankedRetriever   finds sentences in policies keyword search ranked low
                              ──▶ SecondLook        puts one claim and one sentence back to the writing model
                              ──▶ ConflictProbe     looks for a different number or deadline
```

| Part | Switch | What it does |
|---|---|---|
| Ranked search | `--decide rank` | Looks at 40 keyword results and keeps those whose best sentence is rated highest |
| Second look | `--decide second` | For each unproven claim, the best-rated sentence is put to the writing model alone. A quote it then gives must still be found on the page. Otherwise the sentence is shown as the closest statement |
| Conflict check | `--decide conflict` | For a claim with a number or a deadline, looks for a sentence that sets a different one. It is a conflict only if the writing model quotes it and code finds the quote |
| Sentence tags | `tag` | Each policy sentence is tagged once: does it commit the plan, does it set a number, is it a provider's duty. Sentences that commit to nothing are not rated again |
| Guide rating | `guide-tags` | Every Guide sentence is rated as an obligation, on whom, and how firm, with no word matching |
| Independent judge | `judge --decide` | Doubts a proven claim whose quote is rated unlikely, and points at a very likely sentence for an unproven one |

`--decide` alone switches on ranked search, the second look and the conflict check together. With none of them, the tool behaves exactly as before.

**Which model answers.** With `TYPESAFE_API_KEY` set, it is Jev, TypeSafe's decision model, called directly at `api.typesafe.ai`: one request per sentence, charged for reading only.

**Which models, and where that is decided.** `readily/config.py` names the writing model, its effort, and the Jev release, in one small settings object. Keys are secrets and stay in `.env`; everything else about a model is a decision about the app, so it is code. A dated Jev release there keeps the cut-offs steady. Without it, the writing model stands in, asked for a number per sentence at low effort. That is slower and dearer, and is there so the idea can be tried with one key.

**Every rating is remembered** by model, question and sentence, so a rerun costs nothing and gives the same numbers.

**Cut-offs come from the answer key.** `calibrate` rates the sentences the key accepts against random ones from the same policies, and saves two numbers: at or above the first a sentence gets a second look, at or above the second it is shown as the closest statement.

## Results so far

Measured on one sample library and one form, on 7 Dec 2026. These are small samples read by the author, not by a compliance professional. Treat them as a first look, not a benchmark.

**Library:** 373 policies loaded, 251 applying to Medi-Cal, 2,762 searchable passages.

**Form: 64 questions on a hospice letter**

| Verdict | Questions |
|---|---|
| Evidence found | 6 |
| Partly found | 18 |
| Not found | 40 |
| Conflict | 0 |

- 216 claims, 44 with a proven quote. All 44 were rechecked and are word for word on the page cited.
- On 15 questions never used for tuning: 12 agreed with a manual reading, 3 were debatable, none was wrong. All nine "not found" answers in that sample were confirmed by searching the full text of every policy.

**Guide: one 145-page Policy Guide** (extraction only)

- 151 of 151 passages read. 718 obligations, 532 of them on the plan. Every source quote verified on its page.
- 21 of about 237 obliging sentences were left unclaimed, and are listed for a person to read.

## Known limits

- **Strict to a fault.** Many "not found" answers are real gaps, because the main policy predates the letter. Others are cases where the policy says it in different words.
- **Conflicts are under-reported.** A deadline looser than the regulator's is not yet flagged.
- **Keyword search only.** The index has no stemming, and the glossary starts empty.
- **A quote cannot cross a page break.**
- **Questions that point into the regulatory letter** ("the four listed considerations") cannot be answered without that letter, and say so.
- **Guides are not yet checked against the policies**, and are not in the web pages.
- **The filled PDF form** is not built; the export is the CSV gap list.
- **Scanned PDFs** are not supported. The sample files all carry text.
- **One user, no sign-in.** There are no accounts and no password. On a server, anyone with the address can use the app.

## What comes next

In order of value to the analyst:

1. Measure what pinning changes on a labelled set, and cache the pinned text so it costs less per question.
2. Measure each part of the decision model on the labelled set, one at a time, and tag the library.
3. Load the cited letter, and give the model the referenced page with each question.
4. Check Guide obligations against the policies, starting with sections marked as updated.
5. Stemming, a searched-scope line on every row, and quotes across a page break.
6. An answer key for the sample form, written by someone who knows the subject, with the sealed half labelled blind. The scoring code is ready; the labels are not.

## Data, secrets and brand

- **Sample documents are not in this repository.** They live in `data/`, which is ignored, along with the database and every run output.
- **The model key** lives in `.env`, which is ignored. Nothing reads a key from code.
- **The logo** in `readily/web/static/` is Readily's. The headings use Fraunces as a stand-in for Readily's licensed display typeface, and both web fonts load from Google Fonts, so the pages need a connection to look as intended.
