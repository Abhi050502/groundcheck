# groundcheck

A small, deterministic, offline checker that compares an AI answer with a
plain-text policy document. It uses Python 3.10+ and only the standard library.
It does not make network calls, require credentials, or use external models.

This is a lexical grounding heuristic, **not** a semantic fact-checker. A
supported verdict is not a guarantee that a claim is true or authorized.

## Run

From the project directory:

```sh
python checker.py examples/policy.txt examples/supported.txt
python checker.py examples/policy.txt examples/in_between.txt --json
python checker.py REFERENCE.txt ANSWER.txt [--json]
```

Both input files must be UTF-8 plain text. The brackets in the third command
denote an optional flag; do not type them literally. A verdict is a report, not
an execution error, so all successfully checked inputs exit with status 0.
Missing or unreadable inputs produce an argparse error.

Readable output lists each atomic claim, its verdict, content coverage, a
one-line reason, and evidence. JSON output contains the same information in
`overall_verdict`, `overall_reason`, `claims`, and `possibly_left_out`.
Each claim contains `claim`, `verdict`, `coverage` (a fraction between 0
and 1), `reason`, and `evidence`.

## Test

```sh
python -m unittest -v
python -W error -m unittest
```

Both commands passed all 20 tests on Python 3.12.16. The tests include the five
user-authored examples, the omission flag, exact coverage boundaries, rule
priority, negation, numeric normalization, ties, empty inputs, CLI text and
JSON, and repeatability.

### Example results

These are the results of the five user-authored answers, without modifying the
answers or tuning the checker to make them pass.

| File | Overall | Individual claims |
| --- | --- | --- |
| supported.txt | supported | supported, supported, supported |
| unsupported.txt | unsupported | unsupported, unsupported |
| in_between.txt | mixed | supported, partial |
| contradicts.txt | contradicted | contradicted, contradicted |
| off_topic.txt | off_topic | off_topic |

## Verdicts

Rules are applied in this order; an earlier rule wins over a later one.

| Order | Verdict | Condition |
| --- | --- | --- |
| 1 | off_topic | No content-word overlap with any reference sentence. |
| 2 | unsupported | Best-match coverage below 0.5. |
| 3 | contradicted | At least 0.5 coverage, but the presence of negation differs. |
| 4 | contradicted / unsupported | An unmatched claimed number conflicts with a different reference number, or adds a number the reference does not state. |
| 5 | partial | An absolute word (always, all, any, never, only) is present in the claim but absent from the reference. |
| 6 | supported | Coverage at least 0.8, with no earlier mismatch. |
| 7 | partial | Coverage at least 0.5 but below 0.8. |

In the number rule, if all claimed numeric values are found in the reference,
there is no numeric mismatch. If the claim adds values while retaining all
reference values (including when the reference has no numbers), it is
unsupported. Otherwise, an unmatched value in the presence of a different
reference value is treated as a contradiction. Missing reference values alone
do not trigger a numeric contradiction. The comparison is not unit-aware.

The overall verdict is contradicted if any claim is contradicted; supported
if all are supported; off_topic if all are off topic; unsupported if no claim
is supported or partial; mixed otherwise. Empty answers or answers consisting
entirely of recognized pleasantries are unsupported rather than vacuously
supported.

## How the method works

1. Split reference and answer into sentences on terminal punctuation followed
   by whitespace, or blank paragraphs. Split answer sentences again on
   semicolons and comma-prefixed "and" or "but". Remove a fixed list of
   whole-claim pleasantries.
2. Lowercase tokens, remove common stopwords, and apply light suffix stripping.
   Negation words, absolute words, and numbers are checked separately so
   they do not directly inflate content coverage.
3. For each claim, compute the fraction of its distinct content words that
   match a content word in each reference sentence. Words match if equal
   after stemming, or if the shorter word of at least four letters is a
   prefix of the other. The reference with highest coverage wins; the first
   sentence in document order wins ties.
4. Apply the ordered verdict table. Negation is a presence/absence check
   (including common contractions and non-refundable); decimal numerals are
   compared as sets of values. The method does not understand grammatical
   scope or number words.
5. Return the overall verdict. If all references have zero overlap, the
   first sentence is displayed as zero-overlap evidence; if the reference
   is empty, evidence is null.
6. Flag possibly omitted reference sentences that contain a numeral or
   must/only/not and share at least one normalized content word with the
   answer, unless selected as evidence by a claim with positive overlap.
   This is a suggestion to inspect, not an assertion that an omission matters.

The result objects are immutable dataclasses. The core functions operate on
strings and return values; file I/O and printing belong to the command-line
entry point. There is no randomized selection or external data.

## Where it gets it wrong

The following adversarial inputs were actually executed against
`examples/policy.txt` after the regression tests passed. The expected
column describes a human semantic interpretation, not an extra test assertion.
The observed results are unchanged failures.

| Input | Human expectation | Observed overall / claim verdict | Why it fails |
| --- | --- | --- | --- |
| Reimbursements conclude within seven workdays. | Supported (paraphrase of refund timing) | off_topic / off_topic (0%) | No lexical content-word matches; number words are not recognized. |
| Returns are accepted within five days of purchase. | Contradicted | supported / supported (80%) | "five" is an ordinary unmatched word; explicit numeric comparison is bypassed. |
| Returns are accepted within 30 days of purchase and refunds are processed within 7 business days. | Two supported claims | unsupported / unsupported (57.1%) | A missing comma leaves two facts in one claim; the closest sentence lacks the second number. |
| Gift cards are not non-refundable. | Contradicted | supported / supported (100%) | Both texts have a negation marker; the checker cannot resolve double negation. |
| Returns require the original receipt within 30 days. | Supported | unsupported / unsupported (60%) | No one reference sentence contains the receipt requirement and return window together. |
| Orders qualify for free shipping. | Partial or unsupported (missing the $50 condition) | supported / supported (100%) | Claim-only coverage and set comparison of claimed numbers ignore a missing qualifier from the selected sentence. |

Additional design limitations: light prefix matching can conflate unrelated
words; all numerals are values without units or roles, so a changed price and
a changed duration can be confused. An off-topic claim still displays an
arbitrary tie-broken reference sentence as explicitly zero-overlap evidence.
Omission flags can be noisy because shared words do not establish relevance.
Abbreviations, punctuation without separating whitespace, and complex
coordinated clauses can confuse sentence splitting.

### One thing I would change next

Make support qualifier-aware: extract restrictive conditions (for example
"over $50", "within 30 days", and "must include the original receipt") and
check whether a claim preserves the conditions that govern the action it
describes. This would reduce dangerously confident false positives such as
unconditional free shipping while remaining offline and explainable.
