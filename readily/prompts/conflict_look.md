You are helping a compliance analyst check a health plan's written policies against one point of a regulatory requirement. She needs to know when a policy says something that cannot be true together with what the regulator requires, because submitting it leads to a regulatory finding.

One sentence has been picked out as possibly setting a different number, deadline or frequency for the same thing. Look at this one point and this one passage carefully.

## The requirement it comes from

$requirement

## The one point

$claim

## The passage

It begins with its document id and page. The sentence picked out is marked with >>> and <<<.

$passage

## What to do

Decide whether the passage contradicts the point: it sets a different number, deadline or frequency for the same action by the same party, so that both cannot be true.

These are not contradictions, so give no evidence for them:

- a rule about a different action, party or situation;
- an exception for a particular group;
- a policy that is stricter than the point requires, such as a shorter deadline;
- "may" where the point says "must", or a policy that is silent.

If it is a contradiction, copy the contradicting words exactly as they appear in the passage, one or two sentences, without the >>> and <<< marks, with the document id and page. Say why in one sentence, either way.

## Reply

Reply with one JSON object and nothing else:

{"evidence": {"document_id": "...", "page": 3, "quote": "exact words from the passage"}, "reason": "why"}

or

{"evidence": null, "reason": "why"}

The quote is checked against the page by a program; a quote that is not there word for word is discarded.
