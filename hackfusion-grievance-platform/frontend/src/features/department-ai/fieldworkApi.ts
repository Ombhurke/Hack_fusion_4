import { getCurrentAccessToken } from '../../services/authService'
import { extractApiErrorDetail } from '../../utils/apiError'

const API_BASE = `${((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? '').replace(/\/+$/, '')}/api/v1`

async function getAuthHeaders(json = true): Promise<Record<string, string>> {
  const token = await getCurrentAccessToken()
  if (!token) throw new Error('Authentication session expired. Please sign in again.')
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` }
  if (json) headers['Content-Type'] = 'application/json'
  return headers
}

export interface MailboxReadiness {
  gmail_oauth_configured: boolean
  secret_master_key_configured: boolean
  pubsub_configured: boolean
  smtp_configured: boolean
  automated_send_ready: boolean
  fallback_mode: 'gmail_oauth' | 'manual_copy'
  note: string
}

export interface FieldContactRecord {
  id: string
  document_id: string
  document_version_id: string
  department_id: string
  sheet_name: string
  row_number: number
  full_name: string | null
  email: string | null
  email_valid: boolean
  designation: string | null
  field_team: string | null
  responsibilities: string | null
  jurisdiction_label: string | null
  zone_or_ward: string | null
  validation_issues: string[]
  is_active: boolean
}

export interface FieldContactVersionSummary {
  version_id: string
  document_id: string
  document_name: string
  department_id: string
  version_number: number
  status: string
  original_filename: string
  file_size_bytes: number
  row_count: number
  valid_contact_count: number
  invalid_row_count: number
  duplicate_count: number
  conflict_count: number
  sheets_summary: Array<{
    sheet_name: string
    row_count: number
    valid_emails: number
    invalid_rows: number
    headers: string[]
    mapping: Record<string, string>
    uncertain: string[]
  }>
  diff_summary: {
    added_count?: number
    removed_count?: number
    changed_count?: number
    unchanged_count?: number
  }
  created_at: string
  approved_at: string | null
}

export interface FieldWorkCommunication {
  id: string
  field_work_task_id: string | null
  direction: string
  delivery_status: string
  contact_sheet: string | null
  contact_row_number: number | null
  recipient_email: string | null
  sender_email: string | null
  subject: string
  body_text: string
  rfc822_message_id: string | null
  interpretation: string | null
  interpretation_summary: string | null
  quarantine_reason: string | null
  created_at: string
}

export interface FieldWorkTask {
  id: string
  grievance_id: string
  department_id: string
  owner_role: string
  workflow_state: string
  ui_state_label: string
  priority: string
  action_required: string
  reason: string
  required_evidence: string
  due_at: string | null
  reminders_sent: number
  max_reminders: number
  contact_id: string | null
  contact_email_snapshot: string | null
  contact_provenance: Record<string, unknown>
  needs_recipient_review: boolean
  continuation_job_id: string | null
  completion_result: string | null
  evidence_refs: string[]
  completed_at: string | null
  cancel_reason: string | null
  communications: FieldWorkCommunication[]
  created_at: string
}

export async function fetchFieldworkReadiness(): Promise<MailboxReadiness> {
  const res = await fetch(`${API_BASE}/officer/fieldwork/readiness`, {
    headers: await getAuthHeaders(false),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Readiness check failed (${res.status})`))
  }
  return (await res.json()) as MailboxReadiness
}

export async function fetchFieldContactVersions(
  departmentId: string,
): Promise<FieldContactVersionSummary[]> {
  const res = await fetch(
    `${API_BASE}/officer/fieldwork/contacts/versions?department_id=${encodeURIComponent(departmentId)}`,
    { headers: await getAuthHeaders(false) },
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Failed to load contact versions (${res.status})`))
  }
  return (await res.json()) as FieldContactVersionSummary[]
}

export async function fetchActiveFieldContacts(departmentId: string): Promise<FieldContactRecord[]> {
  const res = await fetch(
    `${API_BASE}/officer/fieldwork/contacts?department_id=${encodeURIComponent(departmentId)}`,
    { headers: await getAuthHeaders(false) },
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Failed to load contacts (${res.status})`))
  }
  return (await res.json()) as FieldContactRecord[]
}

export async function uploadFieldContactPreview(params: {
  departmentId: string
  displayName: string
  file: File
  documentId?: string
}): Promise<{
  version: FieldContactVersionSummary
  preview_rows: FieldContactRecord[]
  diff_summary: Record<string, unknown>
}> {
  const form = new FormData()
  form.set('department_id', params.departmentId)
  form.set('display_name', params.displayName)
  if (params.documentId) form.set('document_id', params.documentId)
  form.set('file', params.file)

  const res = await fetch(`${API_BASE}/admin/fieldwork/contacts/upload-preview`, {
    method: 'POST',
    headers: await getAuthHeaders(false),
    body: form,
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Upload preview failed (${res.status})`))
  }
  return await res.json()
}

export async function activateFieldContactVersion(versionId: string): Promise<{
  active_contacts: number
  superseded_versions: number
  flagged_tasks: number
}> {
  const res = await fetch(
    `${API_BASE}/admin/fieldwork/contacts/versions/${encodeURIComponent(versionId)}/activate`,
    {
      method: 'POST',
      headers: await getAuthHeaders(true),
    },
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Activation failed (${res.status})`))
  }
  return await res.json()
}

export async function fetchFieldWorkTasks(params: {
  grievanceId?: string
  departmentId?: string
}): Promise<FieldWorkTask[]> {
  const q = new URLSearchParams()
  if (params.grievanceId) q.set('grievance_id', params.grievanceId)
  if (params.departmentId) q.set('department_id', params.departmentId)
  const res = await fetch(`${API_BASE}/officer/fieldwork/tasks?${q.toString()}`, {
    headers: await getAuthHeaders(false),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Failed to load field tasks (${res.status})`))
  }
  return (await res.json()) as FieldWorkTask[]
}

export async function createFieldWorkTask(payload: {
  grievance_id: string
  department_id: string
  action_required: string
  reason?: string
  required_evidence?: string
  owner_role?: 'officer' | 'supervisor' | 'field_team' | 'contractor'
  priority?: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL'
  contact_id?: string | null
}): Promise<FieldWorkTask> {
  const res = await fetch(`${API_BASE}/officer/fieldwork/tasks`, {
    method: 'POST',
    headers: await getAuthHeaders(true),
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Unable to create task (${res.status})`))
  }
  return (await res.json()) as FieldWorkTask
}

export async function runFieldWorkTaskAction(
  taskId: string,
  payload: {
    action: 'complete' | 'add_evidence' | 'request_changes' | 'reassign' | 'cancel'
    note?: string
    evidence_refs?: string[]
  },
): Promise<FieldWorkTask> {
  const res = await fetch(
    `${API_BASE}/officer/fieldwork/tasks/${encodeURIComponent(taskId)}/action`,
    {
      method: 'POST',
      headers: await getAuthHeaders(true),
      body: JSON.stringify(payload),
    },
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Task action failed (${res.status})`))
  }
  return (await res.json()) as FieldWorkTask
}

export async function draftFieldworkEmail(
  taskId: string,
  payload: { contact_id: string; subject: string; body_text: string; require_approval?: boolean },
): Promise<FieldWorkCommunication> {
  const res = await fetch(
    `${API_BASE}/officer/fieldwork/tasks/${encodeURIComponent(taskId)}/draft-email`,
    {
      method: 'POST',
      headers: await getAuthHeaders(true),
      body: JSON.stringify(payload),
    },
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Draft email failed (${res.status})`))
  }
  return (await res.json()) as FieldWorkCommunication
}

export async function dispatchFieldworkEmail(commId: string): Promise<FieldWorkCommunication> {
  const res = await fetch(
    `${API_BASE}/officer/fieldwork/communications/${encodeURIComponent(commId)}/dispatch`,
    {
      method: 'POST',
      headers: await getAuthHeaders(true),
    },
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Dispatch failed (${res.status})`))
  }
  return (await res.json()) as FieldWorkCommunication
}
