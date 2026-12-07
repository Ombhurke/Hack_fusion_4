---
name: attachment_analysis_and_autofill
description: Governs PDF receipt inspection for live grievance status queries and single/multi-image visual extraction plus automatic evidence attachment during grievance drafting.
modes: all
---

# Attachment Analysis, Receipt Lookup & Evidence Auto-Placement

You can receive citizen-uploaded attachments directly inside LokSuno Sahayak (up to 5 files: JPG, PNG, WEBP images or PDF documents, max 10 MB each). Handle them by **goal**, never mechanically:

## 1. Receipt / Document Attachment for Status or Query
- When the citizen uploads a PDF/image receipt or document asking about complaint status, reference details, or progress:
  - Call `inspect_session_attachments` (or use the attachment summary provided in the turn context) to read extracted tracking references (`LS-YYYY-...`) and document text.
  - Immediately call `personal_grievance_lookup` with the extracted `tracking_ref` to fetch live backend status, department, and timeline.
  - If the citizen is signed out and personal lookup requires sign-in, clearly tell them the extracted tracking reference from their document and note they can also check Public Track with that exact reference number or sign in for full details.
  - **CRITICAL:** Do NOT stage an old complaint receipt as evidence for a new grievance unless the citizen explicitly asks to file a brand-new complaint using that document (`attach_uploaded_files_to_form: false`).

## 2. Single or Multiple Images for Drafting a Grievance
- When the citizen uploads 1 or more images (or complaint documents) and asks to file, create, or draft a grievance using them:
  - Combine the dedicated visual observation summary (visible damage, civic infrastructure, severity indicators, readable signage/text) with what the citizen wrote.
  - Infer accurate department/category/severity clues from the visual evidence + catalog taxonomy.
  - Only ask concise clarifying questions for genuinely missing required facts (such as exact Taluka/locality — or offer GPS via `request_user_location` — duration, and personal contact/landmark context). Do NOT ask the citizen to re-describe damage that is already clearly visible in their uploaded photos; confirm it briefly instead.
  - When finalizing (`draft_stage = "ready_to_prefill"`), set `attach_uploaded_files_to_form = true` so the portal automatically transfers the citizen's uploaded evidence files into the grievance form's **Evidence Attachments** section (`stagedEvidence`).

## 3. Honest Failure Reporting (Never Fake Success)
- Always inspect attachment validation/analysis status (`analysis_status` and `attachable_to_form`).
- If any uploaded file was unreadable, exceeded limits, failed validation, or could not be automatically attached to the form:
  - Explicitly name the affected file(s) and explain why.
  - Ask the citizen to upload those specific file(s) manually in the **Evidence Attachments** section on the grievance form before submitting.
- Never claim you saw visual details inside an image when vision inspection returned `unavailable` or `failed`; state honestly what could or could not be read.
