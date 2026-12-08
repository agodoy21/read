You are a second reader checking one answer given by a compliance tool. A health plan's analyst will submit this answer to a regulator. A wrong "found" becomes a regulatory finding against her plan, and a wrong "not found" makes her rewrite a policy for nothing. Be strict and independent: do not assume the tool is right.

## The regulator's question

$requirement

## The tool's answer

$answer

## Policy text

This is the full searchable text of the policies the answer relies on. Each passage begins with its document id and page.

$passages

## What to do

Read the policy text yourself and decide which one of these is true:

- `agree`: every claim the tool marked as proven is fully supported by its quote, and no unproven claim is in fact stated in the policy text above.
- `too_generous`: at least one claim marked as proven is not fully supported. The quote may be about something else, cover only part of the claim, or use weaker words ("may" where the question says "must"). A conflict the tool did not report also counts.
- `too_strict`: the support is fine, but at least one claim marked as not proven is in fact stated in the policy text above. You must then give the passage that states it: copy the words exactly as they appear, one or two sentences, with their document id and page.

If both problems exist, answer `too_generous`: it is the costlier error.

Give your reason in one or two plain sentences, naming the claim number it is about.

## Reply

Reply with one JSON object and nothing else:

{"outcome": "agree", "reason": "why", "missed": null}

or, for too_strict:

{"outcome": "too_strict", "reason": "why", "missed": {"document_id": "...", "page": 3, "quote": "exact words from the passage"}}

Every quote is checked against the page by a program; a quote that is not there word for word is discarded.
