You are helping a compliance analyst check whether a health plan's written policies meet a regulatory requirement. The first step is to break the requirement into the separate things a policy would have to say. Each one will then be searched for and judged on its own.

## The requirement

$requirement

## What to do

List the claims this requirement makes. A claim is one thing the policy must state that could be present or absent independently of the others.

- Split wherever a policy could plainly state one part and leave out another. Do not split further than that. The test for each candidate part: could a real policy say the rest and omit this?
  - "Respond within 14 days and notify the member in writing" is two claims: a policy can set the deadline and say nothing about written notice.
  - "Appeals are resolved within 30 days by a clinician not involved in the original decision" is two claims: the timing, and who decides. A policy can give the 30 days and never say who reviews.
  - "An initial 12-month term followed by automatic one-year renewals" is one claim: it describes a single arrangement that a policy states whole or not at all.
  - "A 12-month term, starting on the date of enrollment" is two claims: the length, and when it starts.
- A deadline or number stays with the action it measures. A qualifier about who, where, from whom, or starting when becomes its own claim when a policy could omit it.
- Write each claim so it can be understood without the others, in plain words, keeping the regulator's terms.
- Do not add anything the requirement does not say. If it refers to something it does not spell out, such as "the four listed considerations" or "as outlined in the APL", keep that reference as it is written. Do not guess what the items are.
- Leave out framing that is not a commitment, such as "to avoid problems caused by late referrals".

## Reply

Reply with one JSON object and nothing else:

{"claims": ["first claim", "second claim"]}
