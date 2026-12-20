"""Deterministic lexical grounding checks for a policy and an answer."""

import argparse
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
from pathlib import Path
import re
from typing import Optional, Sequence


STOPWORDS = frozenset("""
a an the i me my we us our you your he she it they them their this that
these those is am are was were be being been do does did have has had
can could may might will would shall should to of in on at by for from
with as and or but if so than then there here about into through
within hi hello thanks thank please
""".split())
ABSOLUTES = frozenset({"always", "all", "any", "never", "only"})
NEGATIONS = frozenset({"no", "not", "never", "cannot", "non"})
WORDS = re.compile(r"[a-z]+")
NUMBERS = re.compile(r"(?<!\d)\d+(?:,\d{3})*(?:\.\d+)?")
CLAUSE_BREAK = re.compile(r";\s*|,\s+(?:and|but)\s+", re.IGNORECASE)
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n\s*\n")
PLEASANTRIES = re.compile(
    r"(?:hi|hello|hey)(?: there)?|"
    r"(?:thank you|thanks)(?: so much| very much| for reaching out|"
    r" for contacting us| for asking| for your question)?|"
    r"hope (?:this|that) helps|i hope (?:this|that) helps|"
    r"(?:i am |i'm )?happy to help|"
    r"(?:i am |i'm )?sorry(?: for the inconvenience)?|"
    r"you(?:'re| are) welcome|have a (?:nice|great|good) day|"
    r"(?:please )?let me know if you have (?:any )?(?:other |more )?questions",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ClaimResult:
    claim: str
    verdict: str
    coverage: float
    reason: str
    evidence: Optional[str]


@dataclass(frozen=True)
class CheckResult:
    overall_verdict: str
    overall_reason: str
    claims: tuple[ClaimResult, ...]
    possibly_left_out: tuple[str, ...]


def split_sentences(text: str) -> list[str]:
    """Split on sentence-ending punctuation followed by whitespace."""
    return [piece.strip() for piece in SENTENCE_BREAK.split(text) if piece.strip()]


def is_pleasantry(text: str) -> bool:
    cleaned = " ".join(text.lower().replace("’", "'").split())
    cleaned = cleaned.strip(" .!?")
    return not cleaned or PLEASANTRIES.fullmatch(cleaned) is not None


def extract_claims(answer: str) -> list[str]:
    claims = []
    for sentence in split_sentences(answer):
        for clause in CLAUSE_BREAK.split(sentence):
            clause = clause.strip()
            if clause and not is_pleasantry(clause):
                claims.append(clause)
    return claims


def word_tokens(text: str) -> list[str]:
    lowered = text.lower().replace("’", "'")
    lowered = re.sub(r"\b(?:can't|cannot)\b", "can not", lowered)
    lowered = re.sub(r"\bwon't\b", "will not", lowered)
    lowered = re.sub(r"n't\b", " not", lowered)
    lowered = re.sub(r"\bnonrefundable\b", "non refundable", lowered)
    return WORDS.findall(lowered)


def stem_word(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    for suffix in ("ing", "ed"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            root = word[:-len(suffix)]
            if len(root) > 3 and root[-1] == root[-2] and root[-1] in "bdgmnprt":
                root = root[:-1]
            return root
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def normalize_words(text: str) -> frozenset[str]:
    # Numeric and polarity checks are separate from lexical coverage.
    excluded = STOPWORDS | ABSOLUTES | NEGATIONS
    return frozenset(stem_word(word) for word in word_tokens(text) if word not in excluded)


def words_match(left: str, right: str) -> bool:
    if left == right:
        return True
    if min(len(left), len(right)) < 4:
        return False
    return left.startswith(right) or right.startswith(left)


def calculate_coverage(
    claim_words: frozenset[str], reference_words: frozenset[str]
) -> float:
    if not claim_words:
        return 0.0
    matched = sum(
        any(words_match(word, other) for other in reference_words)
        for word in claim_words
    )
    return matched / len(claim_words)


def find_best_match(
    claim: str, references: Sequence[str]
) -> tuple[Optional[int], float]:
    """Use first-in-document tie breaking, including zero-overlap ties."""
    if not references:
        return None, 0.0
    claim_words = normalize_words(claim)
    best_index = 0
    best_coverage = -1.0
    for index, sentence in enumerate(references):
        coverage = calculate_coverage(claim_words, normalize_words(sentence))
        if coverage > best_coverage:
            best_index = index
            best_coverage = coverage
    return best_index, best_coverage


def has_negation(text: str) -> bool:
    return bool(NEGATIONS.intersection(word_tokens(text)))


def extract_numbers(text: str) -> frozenset[Decimal]:
    return frozenset(Decimal(match.replace(",", "")) for match in NUMBERS.findall(text))


def classify_number_mismatch(claim: str, evidence: str) -> Optional[tuple[str, str]]:
    claimed = extract_numbers(claim)
    stated = extract_numbers(evidence)
    if claimed <= stated:
        return None
    if stated and not stated <= claimed:
        return "contradicted", "A claimed number differs from the closest reference."
    return "unsupported", "The claim adds a number not stated in the closest reference."


def classify_claim(claim: str, evidence: Optional[str], coverage: float) -> ClaimResult:
    if coverage == 0:
        verdict, reason = "off_topic", "No content words overlap the reference."
    elif coverage < 0.5:
        verdict, reason = "unsupported", f"Only {coverage:.0%} of content words match."
    elif evidence is None:
        # Nonzero coverage without evidence is invalid, even for direct callers.
        raise ValueError("Positive coverage requires evidence.")
    elif has_negation(claim) != has_negation(evidence):
        verdict, reason = "contradicted", "The claim and closest reference differ in negation."
    else:
        mismatch = classify_number_mismatch(claim, evidence)
        extra_absolutes = ABSOLUTES.intersection(word_tokens(claim)) - set(word_tokens(evidence))
        if mismatch:
            verdict, reason = mismatch
        elif extra_absolutes:
            words = ", ".join(sorted(extra_absolutes))
            verdict, reason = "partial", f"Adds absolute wording not stated in the reference: {words}."
        elif coverage >= 0.8:
            verdict, reason = "supported", f"{coverage:.0%} content coverage; claimed numbers and negation match."
        else:
            verdict, reason = "partial", f"Only {coverage:.0%} of content words match."
    return ClaimResult(claim, verdict, coverage, reason, evidence)


def find_omissions(
    references: Sequence[str], claims: Sequence[str], used_indices: set[int]
) -> tuple[str, ...]:
    answer_words = normalize_words(" ".join(claims))
    omitted = []
    for index, sentence in enumerate(references):
        if index in used_indices:
            continue
        has_requirement = bool(
            extract_numbers(sentence) or {"must", "only", "not"}.intersection(word_tokens(sentence))
        )
        if has_requirement and calculate_coverage(answer_words, normalize_words(sentence)) > 0:
            omitted.append(sentence)
    return tuple(omitted)


def summarize_verdicts(claims: Sequence[ClaimResult]) -> tuple[str, str]:
    verdicts = {claim.verdict for claim in claims}
    if not verdicts:
        return "unsupported", "The answer contains no checkable claims."
    if "contradicted" in verdicts:
        return "contradicted", "At least one claim contradicts the reference."
    if verdicts == {"supported"}:
        return "supported", "All claims are supported."
    if verdicts == {"off_topic"}:
        return "off_topic", "All claims are off topic."
    if not verdicts.intersection({"supported", "partial"}):
        return "unsupported", "No claim is supported or partially supported."
    return "mixed", "The claims are not all fully supported."


def check_answer(reference: str, answer: str) -> CheckResult:
    references = split_sentences(reference)
    claims = extract_claims(answer)
    results = []
    used_indices = set()
    for claim in claims:
        index, coverage = find_best_match(claim, references)
        evidence = references[index] if index is not None else None
        if index is not None and coverage > 0:
            used_indices.add(index)
        results.append(classify_claim(claim, evidence, coverage))
    overall, reason = summarize_verdicts(results)
    omissions = find_omissions(references, claims, used_indices)
    return CheckResult(overall, reason, tuple(results), omissions)


def format_text(result: CheckResult) -> str:
    lines = [f"Overall: {result.overall_verdict}", f"Reason: {result.overall_reason}"]
    for index, claim in enumerate(result.claims, start=1):
        lines.extend([
            "",
            f"{index}. [{claim.verdict}] {claim.claim}",
            f"   Coverage: {claim.coverage:.0%}",
            f"   Reason: {claim.reason}",
            f"   Evidence: {claim.evidence or '(no reference sentence available)'}",
        ])
    lines.extend(["", "Possibly left out:"])
    if result.possibly_left_out:
        lines.extend(f"- {sentence}" for sentence in result.possibly_left_out)
    else:
        lines.append("(none)")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, help="UTF-8 policy document")
    parser.add_argument("answer", type=Path, help="UTF-8 AI answer")
    parser.add_argument("--json", action="store_true", help="Output JSON instead of readable text")
    args = parser.parse_args(argv)
    try:
        reference = args.reference.read_text(encoding="utf-8")
        answer = args.answer.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        parser.error(str(error))
    result = check_answer(reference, answer)
    if args.json:
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    else:
        print(format_text(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
