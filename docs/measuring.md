# Measuring the tool

[Back to the README](../README.md)

Unit tests prove the rules. They cannot say whether the tool's judgement is good, or whether a change made it better. This page is how that is measured: trials, the answer key they are scored against, the decision model they are used to try, and the results so far.

- [Trials](#trials)
- [The answer key and the scoring](#the-answer-key-and-the-scoring)
- [The decision model](#the-decision-model)
- [Results so far](#results-so-far)
- [Known limits](#known-limits)
- [What comes next](#what-comes-next)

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

## The answer key and the scoring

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

The sample form has an answer key: 43 labelled questions and 21 kept unseen. It was written by three AI readers working blind, and every quote in it was verified on its page in code. It has not been checked by a compliance professional, so read the figures below as a first look.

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

Measured on one sample library, one form and one Guide, on 7 and 8 Dec 2026. The samples are small, and the answer key was written by AI readers, not by a compliance professional. Treat these as a first look, not a benchmark.

**Library:** 373 policies, 251 applying to Medi-Cal, 2,762 searchable passages, 25,904 commitments.

**Form: 64 questions on a hospice letter, 43 of them labelled**

| Trial | Agree (of 43) | Too strict | Too generous | Evidence found | Partly found | Not found | Conflict |
|---|---|---|---|---|---|---|---|
| `baseline` | 24 | 17 | 2 | 5 | 18 | 41 | 0 |
| `pinned` (GG.1503 read in full) | 28 | 14 | 1 | 8 | 18 | 37 | 1 |
| `decide` (the pin, plus the decision model) | 29 | 12 | 1 | 8 | 23 | 32 | 1 |

- Every quote in all three trials was found again on its page: 42 of 42, 48 of 48 and 55 of 55.
- **Pinning the expected policy is a real gain:** four more questions agree, and none broke.
- **The decision model's extra question is not yet one.** Two runs of the same baseline differed on five of the 64 answers, so a gain of one is inside the noise.

**Guide: one 145-page Policy Guide**

- 151 of 151 passages read. 719 obligations, 537 of them on the plan. Every source quote verified on its page.
- 21 things the tool could not vouch for are listed for a person to read: tables, and sentences that say must or shall inside no obligation.
- None of the 537 has been checked against the policies yet.

## Known limits

- **Strict to a fault.** Many "not found" answers are real gaps, because the main policy predates the letter. Others are cases where the policy says it in different words.
- **Conflicts are under-reported.** A deadline looser than the regulator's is not yet flagged.
- **Keyword search only.** The index has no stemming, and the glossary starts empty.
- **A quote cannot cross a page break.**
- **Questions that point into the regulatory letter** ("the four listed considerations") cannot be answered without that letter, and say so.
- **Guide obligations are not yet checked on the real library.** The check is built; the 537 obligations read from the sample Guide have not been run against the policies.
- **The filled PDF form** is not built; the export is the CSV gap list.
- **Scanned PDFs** are not supported. The sample files all carry text.
- **One user, no sign-in.** There are no accounts and no password. On a server, anyone with the address can use the app.

## What comes next

In order of value to the analyst:

1. Check the Guide's obligations against the policies, starting with the sections it marks as updated.
2. Measure each part of the decision model on its own, and repeat the pinned and decision trials on a fresh database.
3. Try search by the sentence as a trial against `pinned`. It is built and switched off.
4. Load the cited letter, and give the model the referenced page with each question.
5. Stemming for evidence search, a searched-scope line on every row, and quotes across a page break.
6. Have someone who knows hospice compliance check the answer key, with the unseen half labelled blind.
