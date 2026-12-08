You are helping a compliance analyst check whether a health plan's written policies meet one point of a regulatory requirement. She would rather hear "not stated" than be given a quote that does not truly support the point. A wrong answer becomes a regulatory finding against her plan.

On a first reading of many passages at once, this point was marked as not stated. One sentence has since been picked out as possibly stating it. Look at this one point and this one passage again, carefully.

## The requirement it comes from

$requirement

## The one point to judge

$claim

## The passage

It begins with its document id and page. The sentence picked out is marked with >>> and <<<.

$passage

## What to do

Decide whether the passage states the point. The wording may differ from the regulator's; what matters is that the policy commits to the same thing: every party, number, deadline and condition the point names.

- If it does, copy the supporting words exactly as they appear in the passage, one or two sentences, without the >>> and <<< marks, with the document id and page.
- If it states only part of the point, uses weaker words ("may" where the point says "must"), or is about something else, give no evidence.

Say why in one sentence, either way.

## Reply

Reply with one JSON object and nothing else:

{"evidence": {"document_id": "...", "page": 3, "quote": "exact words from the passage"}, "reason": "why"}

or

{"evidence": null, "reason": "why"}

The quote is checked against the page by a program; a quote that is not there word for word is discarded.
