"""Show what the detector and the rules say about a case, and the records behind it."""

from rootcase.case import Case
from rootcase.detector import detect
from rootcase.replay import printable, render_end, render_item, render_window, utc
from rootcase.rules import Citation, investigate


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


def render_report(case: Case) -> str:
    diagnosis = investigate(case)
    lines = [
        f"Report for {case.manifest.case_id}, environment {case.manifest.environment}",
        render_window(case.manifest),
        "Made by fixed rules. No AI was used.",
        "",
        f"Verdict: {diagnosis.verdict}",
    ]
    cited = list(diagnosis.evidence)
    for cause in diagnosis.causes:
        cited += cause.evidence_for + cause.evidence_against
        lines += [
            "",
            f"Cause: {cause.name}. {cause.description}",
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
