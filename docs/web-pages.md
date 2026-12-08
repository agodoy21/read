# The web pages, in detail

[Back to the README](../README.md)

Every screen, then how the pages behave: what happens to a dropped file, how a Guide is handled, and what keeps the pages true while work runs in the background.

## The screens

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

Things it is careful about:

- A row that could not be assessed is shown as **Could not assess**, never as "not found".
- **Run** picks up only the rows that are still missing, so a stopped run loses nothing.
- On the Review screen the rows are a slim rail at the left. Under the pointer it opens over the page and names where each row stands; the page itself does not move.
- **View the questionnaire** (or **View the Guide**) opens the whole document over the review, page after page, with the open row's sentence marked.
- A decision that differs from what the tool found asks, once, what she found: she can search the policies for the sentence, name a policy, paste the sentence, or skip all of it. A sentence she gives is looked for on the page like any other quote. Found, it is kept with her decision and can be opened; not found, her words are kept and said to be unproven.
- **Summary** is not the decided rows over again. It says what the deciding has come to: what she decided, which decisions differ from the tool, which have no sentence on file behind them, what the policy owners now have to do, which policies carried the answers, and what is left. Under it every decision is one line; opening one shows the row, to change it or to put its sentence on file.
- **Help me find it** opens the policies over the whole page for the open row. The searches worth trying first are already made out: each claim not yet proven, the deadline it turns on, the policies the tool already quoted, and the whole question. She can type her own words, narrow by program, by kind of sentence and by policy, open any sentence on its page, and save her decision with the sentence she picked.
- **Open** shows the page text with the quote marked. Because the verifier returns the page's own wording, marking it needs no fuzzy matching.
- Undecided rows are exported as undecided, never as answers.
- A banner warns when the policy quoted most does not cite the regulatory letter the form is about.

Keys on the Review screen: `J` next, `K` previous, `A` accept.

## Starting a review

A dropped file is screened before anything is kept. The screen is code, not a model, and the first check that fails gives the reason shown beside the drop area:

| The file | She is told |
|---|---|
| Is over 25 MB | "This file is larger than 25 MB." |
| Is not a PDF, or will not open | "This is not a PDF." or "This PDF is damaged or password-protected." |
| Has no text | "This PDF has no text to read. It may be a scan." |
| Has a policy header | "This is policy GG.1503. Add it under Policies instead." |
| Asks fewer than three questions | "No questions found. Only Submission Review Forms are read here for now." |

A refused file is never written to disk. An accepted one opens a page that shows what was read, before any model is called. Dropping the same form again opens its review as it stands. The run then assesses four questions at a time (`review_workers` in `readily/config.py`), and a row that fails shows as "Could not assess" without stopping the others.

## Guides and letters

This is the half of the job that comes first in the year: read what DHCS published, pull out every obligation, and flag what the policies lack before a questionnaire asks.

- A dropped file is screened like a form: a policy is sent to Policies, a form to Reviews, and a file in which almost nothing says must, shall or required is refused.
- The same bytes open the Guide already on file. The same title, or mostly the same sentences, raises one question: does it replace the one on file? A replaced edition is kept and leaves the list. That is all the versioning there is.
- Nothing is sent to a model until she presses Read. The page then keeps each passage beside what was read from it ("6 obligations", or "none" with the reason), and one line accounts for every passage and every sentence that says must, shall or required.
- **Check against policies** is the review page with the Guide's obligations on the plan as rows. She chooses how much to run first. The export sums her decisions by policy: to update, to fix, to write.
- A form question shows which Guide page it cites, what was read from that page and what she decided there. When the source is not on file, it says so. The earlier decision is shown, never copied.

## Work under way

A review being assessed, a Guide being read and a file being uploaded are shown in one small tray at the bottom left of every page, so she can leave a run and still see it end. It lists several at once, opens on hover and folds to a mark and a number. A finished task says how it went: done, done with issues (how many rows or passages could not be done) or failed (with the reason), and stays until she dismisses it. The background work reports to one registry (`readily/web/activity.py`), and one script asks one address, `/activity`, only while something is running. A page that shows a task of its own, such as a Guide being read or a review being run, marks that part of the page and is kept up to date from the same answer.

## Counts that stay true

No page is shown from a copy the browser kept: Back loads it again. The home page goes further and reloads its counts, in place, whenever anything is written, by her in another tab or by a run in the background. It asks one address, `/changes`, for a mark that moves on every write.

## A hundred Guides, a hundred questionnaires

The home page lists the newest four of each and links to the rest. The counts on every page come from two queries and one pass over the readings, however many there are, and are kept until something is written (`readily/web/remembered.py`). Measured on a copy with 100 Guides of 145 pages, 100 questionnaires and 53,700 obligations: every page under half a second.
