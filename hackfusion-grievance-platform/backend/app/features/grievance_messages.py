"""Presentation for grievance mail and links. Keep the original plain text for replies."""

import re
from html import escape
from urllib.parse import quote, urlsplit


def grievance_url(base: str, tracking_ref: str) -> str:
    """Use the configured frontend, never a request host or a citizen-supplied URL."""
    base = base.strip().rstrip("/")
    ref = tracking_ref.strip()
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or any(c.isspace() or c in '<>"\\' for c in base)
        or ref in {"", ".", ".."}
    ):
        raise ValueError("Invalid public app URL or tracking reference")
    return f"{base}/portal/grievances/{quote(ref, safe='')}"


def map_url(lat: float, lon: float) -> str:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid service pin")
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f}%2C{lon:.6f}"


def template_detail(text: str, url: str | None) -> str:
    """Reserve space for an intact link within the provider adapter's 180 character slot."""
    text = " ".join(text.split())
    if not url:
        return text[:180]
    if len(url) > 180:
        raise ValueError("Link exceeds WhatsApp template variable length")
    available = 180 - len(url) - 3
    if available < 8:
        return url
    if len(text) > available:
        text = text[: available - 1].rstrip() + "…"
    return f"{text} | {url}" if text else url


def citizen_message(body: str, url: str, lang: str = "en") -> str:
    label = {"hi": "शिकायत देखें", "mr": "तक्रार पहा"}.get(lang, "View your grievance")
    return f"{body.rstrip()}\n\n{label}\n{url}"


def _button(url: str, label: str) -> str:
    return (
        '<div style="margin:16px 0 10px">'
        f'<a href="{escape(url, quote=True)}" style="display:inline-block;background:#087566;'
        "border-radius:7px;color:white;padding:12px 18px;font-size:15px;font-weight:bold;"
        f'text-decoration:none">{escape(label)} &rarr;</a></div>'
    )


def render_email(
    subject: str, body: str, *, citizen_link: str | None = None, contractor_base: str | None = None
) -> str:
    """Inline-only email layout. Never interpret a case field as HTML or a user URL as a CTA."""
    title = re.sub(r"^\[[^]]+\]\s*", "", subject)
    ref = re.match(r"^\[([^]]+)\]", subject)
    reference = escape(ref[1]) if ref else ""
    if citizen_link and body.endswith("\nView your grievance\n" + citizen_link):
        body = body.removesuffix("\nView your grievance\n" + citizen_link)
    rows = []
    for line in body.strip().splitlines():
        if not line.strip():
            continue
        safe = escape(line)
        if line in ("FIELD INSPECTION", "SERVICE LOCATION", "PLEASE REPLY IN THIS THREAD"):
            rows.append(
                f'<h3 style="font-size:12px;letter-spacing:1px;color:#087566;margin:22px 0 6px">{safe}</h3>'
            )
        elif not citizen_link and re.fullmatch(
            r"https://www\.google\.com/maps/search/\?api=1&query=-?\d{1,2}\.\d{6}%2C-?\d{1,3}\.\d{6}",
            line,
        ):
            rows.append(_button(line, "Open in Google Maps"))
        elif (
            not citizen_link
            and contractor_base
            and line.startswith("Upload proof photo & GPS form: ")
            and body.endswith(line)
        ):
            url = line.split(": ", 1)[1]
            if url.startswith(
                contractor_base.rstrip("/") + "/contractor/respond?"
            ) and re.fullmatch(
                r"https?://[^/\s]+/contractor/respond\?assignment=[\w-]+&token=[\w-]+", url
            ):
                rows.append(_button(url, "Respond or upload proof"))
            else:
                rows.append(f"<div>{safe}</div>")
        elif re.match(
            r"^(Case  |Work order  |Priority  |Service deadline  |Issue: |Location: |Visit: |Confirm by: |Deadline: )",
            line,
        ):
            label, value = re.split(r"  |: ", line, maxsplit=1)
            rows.append(
                '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
                'style="background:#eff6f6;font-size:14px;border-bottom:2px solid white"><tr>'
                f'<td width="37%" style="padding:9px 12px;color:#44616c">{escape(label)}</td>'
                f'<td style="padding:9px 12px;font-weight:bold">{escape(value)}</td></tr></table>'
            )
        elif line.startswith(("LokSuno •", "This inspection request")):
            rows.append(f'<div style="margin-top:12px;color:#536877;font-size:12px">{safe}</div>')
        else:
            rows.append(f'<div style="margin:6px 0">{safe}</div>')
    if citizen_link:
        rows.append(_button(citizen_link, "View your grievance"))
    section = "Grievance update" if citizen_link else "Field operations"
    return (
        '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;background:#edf2f6">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="#edf2f6">'
        '<tr><td align="center" style="padding:18px 10px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="white" '
        'style="max-width:600px;table-layout:fixed;overflow-wrap:anywhere;font:15px/1.5 Arial,sans-serif;'
        'color:#203949;border-radius:12px;overflow:hidden">'
        '<tr><td bgcolor="#12354b" style="padding:20px 24px;color:white;border-top:5px solid #19b39a">'
        f'<strong style="font-size:21px">LokSuno</strong> &nbsp; {section}'
        f'<div style="color:#bdece6;margin-top:4px">{reference}</div></td></tr>'
        f'<tr><td style="padding:22px 24px"><h2 style="font-size:21px;line-height:1.3;margin:0 0 16px">{escape(title)}</h2>'
        + "".join(rows)
        + "</td></tr></table></td></tr></table></body></html>"
    )
