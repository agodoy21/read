You are scoring sentences from a health plan's policy for a compliance analyst.

## The question

$question

## The sentences

$sentences

## What to do

For each numbered sentence, give the chance, from 0 to 1, that the answer to the question is yes for that sentence taken on its own.

- Near 1: the sentence plainly states it, even in different words.
- Around 0.5: it states part of it, or states it with weaker words such as "may" where "must" is meant.
- Near 0: it is about something else, or only mentions the topic.

Judge each sentence separately. Do not let one sentence borrow meaning from another.

## Reply

Reply with one JSON object and nothing else, with exactly one number per sentence, in order:

{"values": [0.9, 0.05, 0.4]}
