"""Show what the detector and the rules say about a case, and the records behind it."""

from collections.abc import Sequence

from rootcase.case import Case
from rootcase.confirm import Confirmation
from rootcase.detector import detect
from rootcase.guardrails import Answer, Reference
from rootcase.investigator import Investigation
from rootcase.replay import printable, render_end, render_item, render_window, utc
from rootcase.rules import Cause, Citation, Diagnosis, investigate


def render_citations(citations: list[Citation], indent: str) -> list[str]:
    return [f"{indent}{c.evidence_id:<8} {c.kind:<14}  {c.fact}" for c in citations]


def render_detection(case: Case) -> str:
    found = detect(case)
    lines = [
        f"Detector for {case.manifest.case_id}",
        render_window(case.manifest),
        "Made by fixed rules. No AI was used. No cause is named.",
        "",
        f"Status: {found.status}",
    ]
    if found.began_after and found.noticed_at:
        lines += [
            f"  Began between {utc(found.began_after)} and {utc(found.noticed_at)}",
            f"  Could be noticed from {utc(found.noticed_at)}",
        ]
    checks = [f"  - {check}" for check in found.missing_checks]
    lines += [
        "",
        "Evidence",
        *(render_citations(found.evidence, "  ") or ["  none"]),
        "",
        "Missing checks",
        *(checks or ["  none"]),
    ]
    return "\n".join(printable(line) for line in lines)


BY_RULES = "Made by fixed rules. No AI was used."


def render_report(case: Case) -> str:
    return render_diagnosis(case, investigate(case), [BY_RULES])


def render_investigation(case: Case, found: Investigation) -> str:
    """The answer of the model, or the one of the rules, and always which it is."""
    if answer := found.checked.answer:
        diagnosis = with_facts(case, answer)
        made_by = [
            f"Made by the AI model {found.model.name}, not by fixed rules.",
            "  Checked: the model was shown every record that it cites.",
        ]
        if answer.causes:
            made_by += [
                "  Checked by plain code for each cause: its name and its beginning.",
                "  NOT checked: the other words of the model.",
            ]
        else:
            made_by.append("  NOT checked: whether these records support it.")
        if any(result.mark == "not confirmed" for result in found.support):
            made_by.append("  Nobody may act on a cause that is not confirmed.")
    else:
        diagnosis = found.fallback or investigate(case)
        made_by = [
            f"FALLBACK: the AI model {found.model.name} gave no answer that can be used.",
            f"  Reason: {found.checked.problem}",
            BY_RULES,
        ]
    if found.flagged:
        flagged = ["Recorded text that looks like an instruction to the model:"]
        made_by = [*flagged, *(f"  {line}" for line in found.flagged), *made_by]
    return render_diagnosis(case, diagnosis, made_by, found.support)


def with_facts(case: Case, answer: Answer) -> Diagnosis:
    """In the form of the rules. A model cites a record and does not say what it shows."""
    items = {item.id: item for item in case.evidence}

    def cite(references: list[Reference]) -> list[Citation]:
        found = [(r, items[r.evidence_id]) for r in references]
        return [
            Citation(
                evidence_id=r.evidence_id,
                kind=r.kind,
                fact=f"{item.source} of {item.service}, {utc(item.event_time)}",
            )
            for r, item in found
        ]

    causes = [
        Cause(
            name=cause.name,
            description=cause.description,
            trigger=cause.trigger,
            evidence_for=cite(cause.evidence_for),
            evidence_against=cite(cause.evidence_against),
        )
        for cause in answer.causes
    ]
    return Diagnosis(
        verdict=answer.verdict,
        causes=causes,
        evidence=cite(answer.evidence),
        missing_checks=answer.missing_checks,
        next_step=answer.next_step,
    )


def render_support(result: Confirmation) -> list[str]:
    lines = [f"  {result.mark.upper()} by plain code: {result.reason}"]
    if result.citations:
        lines.append(f"  Citations: {result.citations}")
    if result.cited:
        lines += ["  Cited by the model", *render_citations(result.cited, "    ")]
    if result.added:
        lines += ["  Added by plain code", *render_citations(result.added, "    ")]
    return lines


def render_diagnosis(
    case: Case,
    diagnosis: Diagnosis,
    made_by: list[str],
    support: Sequence[Confirmation] = (),
) -> str:
    """`support` has one mark for each cause, or none if the rules made them."""
    lines = [
        f"Report for {case.manifest.case_id}, environment {case.manifest.environment}",
        render_window(case.manifest),
        *made_by,
        "",
        f"Verdict: {diagnosis.verdict}",
    ]
    cited = list(diagnosis.evidence)
    for number, cause in enumerate(diagnosis.causes):
        cited += cause.evidence_for + cause.evidence_against
        marked = support[number : number + 1]
        cited += [c for result in marked for c in result.cited + result.added]
        lines += [
            "",
            f"Cause: {cause.name}. {cause.description}",
            *(line for result in marked for line in render_support(result)),
            f"  Started by {cause.trigger}",
            "  Evidence for",
            *render_citations(cause.evidence_for, "    "),
            "  Evidence against",
            *(render_citations(cause.evidence_against, "    ") or ["    none found"]),
        ]

    ids = {citation.evidence_id for citation in cited}
    checks = [f"  - {check}" for check in diagnosis.missing_checks]
    lines += [
        "",
        "How the checkouts went",
        *(render_citations(diagnosis.evidence, "  ") or ["  unknown"]),
        "",
        "Missing checks",
        *(checks or ["  none"]),
        "",
        f"Next step: {diagnosis.next_step}",
        *render_end(case),
        "",
        "Cited records",
        *(
            render_item(item, case.manifest.cutoff)
            for item in case.evidence
            if item.id in ids
        ),
    ]
    return "\n".join(printable(line) for line in lines)
