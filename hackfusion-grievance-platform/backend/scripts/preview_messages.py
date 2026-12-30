"""Generate an offline, synthetic preview. Run python -m scripts.preview_messages <file.html>."""

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.features.grievance_messages import (
    citizen_message,
    grievance_url,
    render_email,
    template_detail,
)
from app.features.v4_investigation.autonomous_execution import build_autonomous_inspection_email
from app.features.v4_investigation.field_dispatch import ServicePin
from app.features.whatsapp.templates import (
    build_milestone_message,
    build_verification_message,
    build_work_order_content,
    render_contractor_whatsapp_message,
)

REF = "LS-2026-1042"
DEPT = "Water Supply"
TITLE = "Irregular water supply in Nanded"
WO = "WO-2048"
AREA = "Vazirabad, Nanded"
PROOF = "Record supply times and pressure at the site."
DUE = datetime(2027, 1, 8, 11, 30, tzinfo=UTC)
PORTAL = grievance_url("https://portal.example.org", REF)
PIN = ServicePin(19.15, 77.32, 12)


def examples():
    items = []

    def add(group, name, subject, text, wa, note="", *, citizen=False, slots=None, buttons=False):
        items.append(
            dict(
                group=group,
                name=name,
                subject=subject,
                text=text,
                wa=wa,
                note=note,
                html=render_email(
                    subject,
                    text,
                    citizen_link=PORTAL if citizen else None,
                    contractor_base="https://portal.example.org",
                )
                if text
                else "",
                slots=slots,
                buttons=buttons,
            )
        )

    common = dict(
        tracking_ref=REF,
        department_name=DEPT,
        department_code="D002",
        work_order_id=WO,
        title=TITLE,
        sla_due_at=DUE,
        priority="MEDIUM",
    )
    order = build_work_order_content(
        **common,
        broad_locality=AREA,
        evidence_required=PROOF,
        work_order_title="Inspect the site and report findings and any work completed.",
    )
    for pin in (PIN, None):
        subject, text = build_autonomous_inspection_email(
            **common,
            category_id="C004",
            locality=AREA,
            site_pin=pin.label if pin else None,
            evidence_guidance=PROOF,
            policy_version="v4",
            contract_authority_verified=False,
        )
        site = pin.label if pin else "No confirmed pin. Confirm the site before travel."
        content = order.model_copy(update={"allowed_location": AREA + "\n" + site})
        slot = (
            template_detail(f"{PROOF} | {pin.coordinates} | {AREA}", pin.url)
            if pin
            else f"{PROOF} | {AREA} | Confirm site before travel"
        )
        add(
            "Field team",
            "Site inspection" if pin else "No confirmed pin",
            subject,
            text,
            render_contractor_whatsapp_message(content),
            "The agent selects one eligible channel. Only a confirmed, shareable service pin opens Google Maps.",
            slots=[REF, WO, slot],
        )

    for reassigned in (False, True):
        heading = "Reassigned Task" if reassigned else "Task"
        title = (
            "Reassigned LokSuno Work Order"
            if reassigned
            else "LokSuno Field Assignment — Confirm by 07 Jan 09:00 UTC"
        )
        msg = (
            f"LokSuno {heading} [{REF}]\nIssue: {TITLE}\nLocation: {AREA}\n{PIN.label}\n"
            "Instructions: Inspect the valve and record the supply interval.\n"
            "Visit: 2027-01-08 (10:00 - 12:00)\nConfirm by: 2027-01-07 09:00 UTC\n"
            + ("" if reassigned else "Deadline: 2027-01-08 11:30 UTC\n")
            + "\nReply ACCEPT or REJECT on WhatsApp.\nUpload proof photo & GPS form: "
            "https://portal.example.org/contractor/respond?assignment=example&token=demo"
        )
        add(
            "Field team",
            "Reassignment" if reassigned else "Scheduled visit",
            f"[{REF}] {title}",
            msg,
            msg,
            "Scheduled visits also include a private response and proof form. This sample form is inactive.",
            slots=[REF, "example", template_detail("Completion photos", PIN.url)],
        )
    msg = (
        f"LokSuno Evidence Rejected [{REF}]: Officer requested rework (Missing site photographs). "
        f"Please remediate and upload revised completion photographs.\n\n{PIN.label}"
    )
    add(
        "Field team",
        "Rework requested",
        f"[{REF}] Rework Required — Completion Evidence Rejected",
        msg,
        msg,
    )

    for label, subject, body in [
        (
            "Forwarded",
            "Grievance Forwarded to Water Supply",
            f"LokSuno Grievance Update [{REF}]: Your grievance has been received and forwarded to {DEPT} for review and field scheduling.",
        ),
        (
            "Visit scheduled",
            "Field Work Scheduled (Water Supply)",
            f"Update on LokSuno Grievance {REF} ({DEPT}): An officer has reviewed and scheduled field inspection for 2027-01-08 (10:00 - 12:00). Expected resolution deadline: 2027-01-08 11:30 UTC. Awaiting contractor confirmation.",
        ),
        (
            "Visit confirmed",
            "Contractor Assignment Confirmed",
            f"LokSuno Confirmation [{REF}]: Contractor (Water Team A) has accepted your municipal work assignment. Scheduled visit: 2027-01-08 (10:00 - 12:00). Expected resolution deadline: 2027-01-08 11:30 UTC.",
        ),
        (
            "Team changed",
            "Contractor Reassignment Update",
            f"Update on LokSuno Grievance {REF} ({DEPT}): Work assignment has been reassigned to Water Team B (visit planned for 2027-01-08 10:00 - 12:00, expected resolution: 2027-01-08 11:30 UTC). Awaiting contractor confirmation.",
        ),
        (
            "Completion verified",
            "Work Verified & RESOLVED",
            f"LokSuno Grievance {REF} ({DEPT}) is now RESOLVED. An officer has verified the completion evidence. Open your grievance to review the result and share feedback.",
        ),
    ]:
        msg = citizen_message(body, PORTAL)
        add("Citizen · visits", label, f"[{REF}] {subject}", msg, msg, citizen=True)

    kinds = [
        "SUBMITTED",
        "DEPARTMENT_ASSIGNED",
        "WORK_STARTED",
        "IMPORTANT_PROGRESS",
        "VERIFICATION_REQUESTED",
        "DELAY_ESCALATION",
        "RESOLVED",
        "REOPENED",
        "REJECTED",
    ]
    for lang, label, issue in [
        ("en", "English", TITLE),
        ("hi", "हिन्दी", "नांदेड़ में अनियमित जलापूर्ति"),
        ("mr", "मराठी", "नांदेडमध्ये अनियमित पाणीपुरवठा"),
    ]:
        deadline = "2027-01-15T11:30:00+00:00"
        msg = build_verification_message(
            tracking_ref=REF,
            issue_short=issue,
            deadline_label=deadline,
            portal_url=PORTAL,
            lang=lang,
        )
        add(
            "Citizen · feedback",
            label,
            "",
            "",
            msg,
            "A field report is a claim. The citizen can reply or open the grievance. An officer reviews the result.",
            slots=[REF, template_detail(issue, PORTAL), deadline],
            buttons=True,
        )
        for kind in kinds:
            msg = build_milestone_message(
                tracking_ref=REF,
                event_kind=kind,
                lang=lang,
                portal_url=PORTAL,
                department_name=DEPT,
                sla_due_at=DUE,
            )
            add(
                "WhatsApp · " + label,
                kind.replace("_", " ").capitalize(),
                "",
                "",
                msg,
                "The citizen signs in to see the case. No worker actions or service coordinates are shared.",
                slots=[REF, template_detail(kind, PORTAL)],
            )
    workflows = subprocess.run(
        ["node", str(Path(__file__).with_name("preview_workflows.cjs"))],
        input=json.dumps({"REF": REF, "PORTAL": PORTAL, "map": PIN.url}),
        encoding="utf8",
        capture_output=True,
        check=True,
    )
    items.extend(json.loads(workflows.stdout))
    return items


if __name__ == "__main__":
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    data = json.dumps(examples(), ensure_ascii=False).replace("<", "\\u003c")
    Path(sys.argv[1]).write_text(template.replace("/*EXAMPLES*/[]", data), encoding="utf8")
