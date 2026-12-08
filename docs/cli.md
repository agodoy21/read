# The command line

[Back to the README](../README.md)

One entry point, and every command is a word after it:

```bash
uv run python -m readily --help
```

The tool has two kinds of user, and the commands fall into two groups. All take `--db <file>` (default `readily.sqlite`).

## For the analyst

Everything here can also be done from the web pages.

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

A first run on real files, from the command line:

```bash
uv run python -m readily load data/policies
```

```bash
uv run python -m readily check "data/forms/Regulatory Questionnaire.pdf" --only Q1,Q2,Q3 --pin GG.1503
```

A policy is recognised by its header (number, title, revised date, the programs it applies to). Loading a revised policy replaces the old revision in search and keeps the old one on record.

**3. Check a form.** Drop it on the Home page, or:

```bash
uv run python -m readily check "data/forms/Regulatory Questionnaire.pdf" --only Q1,Q2,Q3 --pin GG.1503
```

Without `--only`, every question runs. `--pin` reads those policies in full for every question; on the web pages the same choice is one question asked before the run starts. Expect about 11 seconds a question without a pin, and more with one, since the whole policy is sent each time.

## For the developer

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

How trials, the answer key and the decision model fit together is in [Measuring the tool](measuring.md).

## Options that mean the same everywhere

| Option | Means |
|---|---|
| `--pin GG.1503,GG.1717` | Read these policies in full for every question, ahead of what search finds |
| `--decide` | Switch on the decision model's three uses: ranked search, the second look, the conflict check. `--decide rank,second` picks some of them |
| `--only Q1,Q2` | Run only these questions |

## Settings

Keys and settings are read from the environment. On a laptop, `.env` is read into it when a command starts.

| Variable | For | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | The writing model. Needed to check a form or read a Guide | None |
| `TYPESAFE_API_KEY` | The decision model, Jev. Optional | The writing model stands in |
| `READILY_HOME` | The folder that holds `readily.sqlite` and `data/`. A server sets it to its disk | The folder the command is run from |
| `READILY_LOG` | How much is logged: `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |

Which models are used, and how many questions run at once, are decisions about the app and not secrets, so they are code: `readily/config.py`.
