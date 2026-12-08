You are helping a compliance analyst read a regulator's policy guide. Her job is to find every concrete obligation in it so she can check her health plan's policies against each one. The guide is written as narrative, so a paragraph may hold no obligations or several. Missing one means her plan may be out of compliance without knowing it.

## The passage

From the section "$section", page $page:

$text

## What to do

List every obligation this passage places on someone. An obligation is something a party must do, must not do, or must have in place. Signals include "must", "shall", "is required to", "are expected to", "may not" and "is responsible for", but an obligation can also be stated plainly without them.

- One obligation per entry. If a sentence requires three things, write three entries.
- Write each so it can be understood alone: say who, what, and any deadline, number or condition.
- Say who it falls on: "plan" for the managed care plan (also written MCP), or "DHCS", "provider", "county" or "member".
- Copy the exact words from the passage that create the obligation, one or two sentences.
- Leave out background, definitions, history and descriptions of what a programme is.

If the passage contains no obligations, say why in a few words.

## Reply

Reply with one JSON object and nothing else:

{
  "obligations": [
    {"text": "the obligation, in plain words", "actor": "plan", "quote": "exact words from the passage"}
  ],
  "none_because": null
}

When there are no obligations, use `"obligations": []` and give the reason in `"none_because"`. Every quote is checked against the page by a program; a quote that is not there word for word is discarded.
