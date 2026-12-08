# Readily Module

Checks a regulator's questions against a health plan's policies, and proves every answer on the page.

A compliance analyst at a Medi-Cal managed care plan receives a Submission Review Form of 60 to 200 questions, and has to find, in some 300 policy documents, the sentence that answers each one. Earlier in the year the regulator publishes Policy Guides, and every obligation buried in them has to be found and checked the same way. This tool does the finding. The analyst decides every row.

**It never states compliance, and it never shows a quote that code has not found on the page it cites.**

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

1. A form or a Guide is read into **requirements**, and each requirement is split into **claims**: the separate points a policy would have to state.
2. Each claim is **searched** for in the current revision of every policy. A policy the analyst pins is read in full.
3. A model may offer one **quote** per claim. Code looks for that quote on the cited page, and discards it if it is not there.
4. The **verdict is a count** of proven claims: evidence found, partly found, not found, or conflict. Code can lower a verdict. It can never raise one.
5. The analyst **accepts or changes** each row. Decisions are appended, never overwritten.

## Quick start

Requires [uv](https://docs.astral.sh/uv/). No files and no model key are needed.

```bash
uv sync
```

```bash
uv run python -m readily demo
```

```bash
uv run python -m readily serve
```

Open <http://127.0.0.1:8787>. The demo adds two invented policies and a five-question review, one row of each verdict.

## Your own files

1. **A model key.** Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY`. `.env` is never committed.
2. **The policies.** Use *Add or update policies* on the Policies page, or load a folder:

   ```bash
   uv run python -m readily load data/policies
   ```

3. **A form or a Guide.** Drop it on the home page. It is screened first, and nothing is sent to a model until you start the run.

If your shell sets `ANTHROPIC_BASE_URL`, unset it first: it redirects the model calls.

## The pages

| Page | What it is for |
|---|---|
| **Home** | The two tasks, review a Guide and review a questionnaire, and what is on file |
| **Review** | One row at a time: its claims, each quote with policy and page, and the decision. *Decide* holds the rows still open; *Summary* holds what was decided |
| **Guides and Obligations** | Each Guide beside the obligations read from it, and one list of everything the plan must do |
| **Policies and Commitments** | Each policy sentence by sentence, with what rests on it, and a search across all of them |
| **Export** | The gap list as CSV: what to write, update or fix |

A row that could not be assessed says so, and is never shown as "not found". A tray on every page shows the work under way, so a run can be left and still be seen to end.

## Stack

Python 3.12 with `uv`. SQLite, one file. FastAPI with pages rendered on the server, and no front-end build. The model sits behind one interface, so every rule is tested with a fake: 198 tests, none of which calls a model.

## Deploying

`render.yaml` is the whole deployment on Render: one web service and a small disk. In the dashboard choose **New**, **Blueprint**, and pick this repository.

There is no sign-in. Anyone with the address can read the policies and spend the model key, so keep the address private.

## Known limits

- **Strict to a fault.** Some "not found" answers are real gaps. Others are the policy saying it in different words.
- **Conflicts are under-reported.** A deadline looser than the regulator's is not yet flagged.
- **A quote cannot cross a page break**, and scanned PDFs are not read.
- **One user.** There are no accounts.

## Documentation

- [The command line](docs/cli.md): every command, and the settings read from the environment.
- [The web pages, in detail](docs/web-pages.md): every screen, upload screening, Guides and newer editions.
- [Design and development](docs/design.md): how a finding is made, the layout, the rules the code keeps, tests and checks.
- [Measuring the tool](docs/measuring.md): trials, the answer key, the decision model, results so far, and every known limit.
- [Deploying on Render](docs/deploying.md): the steps, and how to put an existing library on the disk.

## Data and brand

The sample documents, the database and `.env` are ignored by git and are not in this repository. The logo is Readily's. The headings use Fraunces as a stand-in for Readily's licensed display typeface.
