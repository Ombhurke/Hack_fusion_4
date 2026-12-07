/*
 * Adapted from OpenMausBot / Ylar (src/components/bot-settings/sections.ts)
 * Copyright 2026 Milind Soni and OpenMausBot contributors — Apache License 2.0.
 */

export type DepartmentAiSectionId =
  | 'identity'
  | 'instructions'
  | 'model'
  | 'scope'
  | 'tools'
  | 'connectors'
  | 'knowledge'
  | 'safety'
  | 'preview'
  | 'revisions'
  | 'operations'
  | 'departments'

export interface DepartmentAiSectionMeta {
  id: DepartmentAiSectionId
  label: string
  description: string
  keywords: string[]
}

export const DEPARTMENT_AI_SECTIONS: readonly DepartmentAiSectionMeta[] = [
  {
    id: 'identity',
    label: 'Identity & Template',
    description: 'Employee display name, operational status, purpose, and optional reusable template.',
    keywords: ['name', 'purpose', 'template', 'status', 'identity'],
  },
  {
    id: 'instructions',
    label: 'Instructions',
    description: 'Department-specific guidance and triage conventions.',
    keywords: ['prompt', 'instructions', 'guidance', 'rules'],
  },
  {
    id: 'model',
    label: 'Model & Limits',
    description: 'Provider selection, model identifier, temperature, and per-run operational caps.',
    keywords: ['model', 'provider', 'gemini', 'openai', 'limits', 'tokens', 'steps'],
  },
  {
    id: 'scope',
    label: 'Jurisdiction Scope',
    description: 'Restrict employee operation to all or selected department jurisdictions.',
    keywords: ['jurisdiction', 'scope', 'ward', 'taluka', 'department'],
  },
  {
    id: 'tools',
    label: 'Capabilities & Tools',
    description: 'Allowlisted capabilities and per-tool allow / require approval / deny grants.',
    keywords: ['tools', 'grants', 'permissions', 'capabilities', 'approval'],
  },
  {
    id: 'connectors',
    label: 'Connectors (Refs)',
    description: 'Non-secret connector endpoints and secret-ref pointers with verification state.',
    keywords: ['connector', 'mcp', 'gmail', 'secret', 'health', 'verification'],
  },
  {
    id: 'knowledge',
    label: 'Knowledge & RAG',
    description: 'Manage department SOPs, policy documents, embedding index health, and revocations.',
    keywords: ['knowledge', 'rag', 'policy', 'sop', 'embedding', 'reindex'],
  },
  {
    id: 'safety',
    label: 'Safety & Escalation',
    description: 'Approval gates, escalation role, and non-weakening platform policy locks.',
    keywords: ['safety', 'escalation', 'sensitive', 'policy', 'supervisor'],
  },
  {
    id: 'preview',
    label: 'Preview & Publish',
    description: 'Validate draft configuration, inspect effective prompt, and publish an immutable revision.',
    keywords: ['preview', 'validate', 'publish', 'revision', 'sha256'],
  },
  {
    id: 'revisions',
    label: 'Revision History',
    description: 'Immutable published revisions pinned by future department agent runs.',
    keywords: ['history', 'revisions', 'audit', 'published'],
  },
  {
    id: 'operations',
    label: 'Operations & Budgets',
    description: 'Real provider readiness, daily run budgets, queue/dead-letter controls, and run recovery.',
    keywords: ['operations', 'health', 'budget', 'queue', 'dead-letter', 'retry', 'rollback', 'pause'],
  },
  {
    id: 'departments',
    label: 'Departments & Splits',
    description: 'Add new departments from config and preview/apply reviewed department splits.',
    keywords: ['department', 'add', 'split', 'routing', 'effective', 'provisioning'],
  },
]

export function filterSectionsByQuery(query: string): DepartmentAiSectionMeta[] {
  const q = query.trim().toLowerCase()
  if (!q) return [...DEPARTMENT_AI_SECTIONS]
  return DEPARTMENT_AI_SECTIONS.filter(
    (section) =>
      section.label.toLowerCase().includes(q) ||
      section.description.toLowerCase().includes(q) ||
      section.keywords.some((kw) => kw.includes(q)),
  )
}
