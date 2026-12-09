import type {
  AdminAiCatalogResponse,
  AgentStatus,
  AgentTemplateSummary,
  ApprovalMode,
  DepartmentAgentRecord,
  DepartmentAgentRevisionRecord,
  DepartmentEmployeeDraftInput,
  DepartmentReferenceOption,
  DraftValidationPreviewResponse,
  EscalationRole,
  JurisdictionReferenceOption,
  ModelProviderId,
  ScopeMode,
} from '../types'
import { AdminKnowledgePanel } from './AdminKnowledgePanel'
import { ConnectorBindingsPanel } from './ConnectorBindingsPanel'
import { DepartmentMailboxAdminPanel } from './DepartmentMailboxAdminPanel'
import { DepartmentProvisioningAndSplitPanel } from './DepartmentProvisioningAndSplitPanel'
import { OperationsControlPanel } from './OperationsControlPanel'
import { PromptPreview } from './PromptPreview'
import { ToolSelectionCard } from './ToolSelectionCard'
import { RevisionHistoryPanel } from './ValidationBanner'
import type { DepartmentAiSectionId } from './sections'

interface AdminEmployeeEditorSectionsProps {
  activeSection: DepartmentAiSectionId
  draft: DepartmentEmployeeDraftInput
  setDraft: (next: DepartmentEmployeeDraftInput) => void
  catalog: AdminAiCatalogResponse
  templates: AgentTemplateSummary[]
  selectedDept: DepartmentReferenceOption
  selectedPersistedEmployee: DepartmentAgentRecord | null
  selectedProviderMeta: AdminAiCatalogResponse['providers'][number] | undefined
  departmentJurisdictions: JurisdictionReferenceOption[]
  preview: DraftValidationPreviewResponse | null
  isValidating: boolean
  isPublishing: boolean
  publishNote: string
  setPublishNote: (note: string) => void
  revisions: DepartmentAgentRevisionRecord[]
  rollingBackId: string | null
  showTemplateCreator: boolean
  setShowTemplateCreator: (updater: (prev: boolean) => boolean) => void
  templateKeyInput: string
  setTemplateKeyInput: (value: string) => void
  templateNameInput: string
  setTemplateNameInput: (value: string) => void
  templateDescInput: string
  setTemplateDescInput: (value: string) => void
  onApplyTemplate: (templateId: string) => void
  onSaveNewTemplateVersion: () => Promise<void>
  onSaveCurrentAsTemplate: () => Promise<void>
  onPublish: () => Promise<void>
  onRollbackRevision: (revisionId: string) => Promise<void>
  onCatalogChanged: () => Promise<void>
  mailboxRefreshKey?: number
}

export function AdminEmployeeEditorSections({
  activeSection,
  draft,
  setDraft,
  catalog,
  templates,
  selectedDept,
  selectedPersistedEmployee,
  selectedProviderMeta,
  departmentJurisdictions,
  preview,
  isValidating,
  isPublishing,
  publishNote,
  setPublishNote,
  revisions,
  rollingBackId,
  showTemplateCreator,
  setShowTemplateCreator,
  templateKeyInput,
  setTemplateKeyInput,
  templateNameInput,
  setTemplateNameInput,
  templateDescInput,
  setTemplateDescInput,
  onApplyTemplate,
  onSaveNewTemplateVersion,
  onSaveCurrentAsTemplate,
  onPublish,
  onRollbackRevision,
  onCatalogChanged,
  mailboxRefreshKey = 0,
}: AdminEmployeeEditorSectionsProps) {
  return (
    <>
      {activeSection === 'identity' ? (
        <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Identity & Reusable Template
          </h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="employee-name" className="block text-xs font-medium text-[var(--ls-ink)]">
                Employee Name
              </label>
              <input
                id="employee-name"
                type="text"
                value={draft.employee_name}
                onChange={(e) => setDraft({ ...draft, employee_name: e.target.value })}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label htmlFor="employee-status" className="block text-xs font-medium text-[var(--ls-ink)]">
                Employee Status
              </label>
              <select
                id="employee-status"
                value={draft.status}
                onChange={(e) => setDraft({ ...draft, status: e.target.value as AgentStatus })}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              >
                <option value="draft">Draft</option>
                <option value="active">Active</option>
                <option value="paused">Paused</option>
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="employee-purpose" className="block text-xs font-medium text-[var(--ls-ink)]">
              Purpose Statement
            </label>
            <textarea
              id="employee-purpose"
              rows={2}
              value={draft.purpose}
              onChange={(e) => setDraft({ ...draft, purpose: e.target.value })}
              className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
            />
          </div>

          <div className="border-t border-[var(--ls-border)] pt-3">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div className="min-w-[240px] flex-1">
                <label htmlFor="template-select" className="block text-xs font-medium text-[var(--ls-ink)]">
                  Apply Reusable Template ({templates.length} available)
                </label>
                <select
                  id="template-select"
                  value={draft.template_id ?? ''}
                  onChange={(e) => onApplyTemplate(e.target.value)}
                  className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs"
                >
                  <option value="">— Select template to load defaults —</option>
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.display_name} ({t.template_key} · v{t.latest_version?.version_number ?? 1})
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {draft.template_id ? (
                  <button
                    type="button"
                    onClick={() => void onSaveNewTemplateVersion()}
                    className="rounded border border-[#14213d] bg-white px-3 py-1.5 text-xs font-medium text-[#14213d] hover:bg-slate-50"
                  >
                    New Template Version
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => setShowTemplateCreator((v) => !v)}
                  className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-slate-50"
                >
                  {showTemplateCreator ? 'Cancel Template' : 'Save Draft as Template'}
                </button>
              </div>
            </div>

            {showTemplateCreator ? (
              <div className="mt-3 grid grid-cols-1 gap-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3 sm:grid-cols-3">
                <input
                  type="text"
                  placeholder="template_key (e.g. civic_field_ops)"
                  value={templateKeyInput}
                  onChange={(e) => setTemplateKeyInput(e.target.value)}
                  className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 font-mono text-xs"
                />
                <input
                  type="text"
                  placeholder="Template display name"
                  value={templateNameInput}
                  onChange={(e) => setTemplateNameInput(e.target.value)}
                  className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                />
                <div className="flex gap-2">
                  <input
                    type="text"
                    placeholder="Short description"
                    value={templateDescInput}
                    onChange={(e) => setTemplateDescInput(e.target.value)}
                    className="min-w-0 flex-1 rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    onClick={() => void onSaveCurrentAsTemplate()}
                    className="rounded bg-[#8b1e24] px-3 py-1.5 text-xs font-medium text-white"
                  >
                    Create
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        </section>
      ) : null}

      {activeSection === 'instructions' ? (
        <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Department System Instructions</h3>
          <p className="text-xs text-[var(--ls-muted)]">
            Specify department triage conventions, escalation criteria, and domain reminders. Do not paste API keys or secrets.
          </p>
          <textarea
            aria-label="Department system instructions"
            rows={10}
            value={draft.instructions}
            onChange={(e) => setDraft({ ...draft, instructions: e.target.value })}
            placeholder="Enter role-specific operational guidance for this department…"
            className="w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 font-mono text-xs leading-relaxed"
          />
        </section>
      ) : null}

      {activeSection === 'model' ? (
        <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Model Selection & Operational Limits</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label htmlFor="model-provider" className="block text-xs font-medium text-[var(--ls-ink)]">
                Model Provider
              </label>
              <select
                id="model-provider"
                value={draft.model_provider}
                onChange={(e) => {
                  const nextProvider = e.target.value as ModelProviderId
                  const nextMeta = catalog.providers.find((p) => p.provider_id === nextProvider)
                  setDraft({
                    ...draft,
                    model_provider: nextProvider,
                    model_name: nextMeta?.supported_models[0] ?? draft.model_name,
                  })
                }}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              >
                {catalog.providers.map((p) => (
                  <option key={p.provider_id} value={p.provider_id}>
                    {p.display_name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="model-name" className="block text-xs font-medium text-[var(--ls-ink)]">
                Model Name
              </label>
              <input
                id="model-name"
                list="provider-model-options"
                type="text"
                value={draft.model_name}
                onChange={(e) => setDraft({ ...draft, model_name: e.target.value })}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 font-mono text-xs"
              />
              <datalist id="provider-model-options">
                {(selectedProviderMeta?.supported_models ?? []).map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
            </div>
            <div>
              <label htmlFor="model-temp" className="block text-xs font-medium text-[var(--ls-ink)]">
                Temperature ({draft.temperature.toFixed(2)})
              </label>
              <input
                id="model-temp"
                type="number"
                min={0}
                max={1}
                step={0.05}
                value={draft.temperature}
                onChange={(e) => setDraft({ ...draft, temperature: Number(e.target.value) || 0 })}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 border-t border-[var(--ls-border)] pt-3 sm:grid-cols-5">
            <div>
              <label htmlFor="lim-steps" className="block text-xs text-[var(--ls-muted)]">
                Max Steps / Run
              </label>
              <input
                id="lim-steps"
                type="number"
                min={1}
                max={25}
                value={draft.operational_limits.max_steps_per_run}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    operational_limits: {
                      ...draft.operational_limits,
                      max_steps_per_run: Number(e.target.value) || 1,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label htmlFor="lim-tools" className="block text-xs text-[var(--ls-muted)]">
                Max Tool Calls
              </label>
              <input
                id="lim-tools"
                type="number"
                min={1}
                max={50}
                value={draft.operational_limits.max_tool_calls_per_run}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    operational_limits: {
                      ...draft.operational_limits,
                      max_tool_calls_per_run: Number(e.target.value) || 1,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label htmlFor="lim-daily" className="block text-xs text-[var(--ls-muted)]">
                Max Daily Runs
              </label>
              <input
                id="lim-daily"
                type="number"
                min={1}
                max={5000}
                value={draft.operational_limits.max_daily_runs}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    operational_limits: {
                      ...draft.operational_limits,
                      max_daily_runs: Number(e.target.value) || 1,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label htmlFor="lim-tokens" className="block text-xs text-[var(--ls-muted)]">
                Max Tokens
              </label>
              <input
                id="lim-tokens"
                type="number"
                min={512}
                max={64000}
                step={512}
                value={draft.operational_limits.max_tokens_per_run}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    operational_limits: {
                      ...draft.operational_limits,
                      max_tokens_per_run: Number(e.target.value) || 512,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label htmlFor="lim-timeout" className="block text-xs text-[var(--ls-muted)]">
                Timeout (sec)
              </label>
              <input
                id="lim-timeout"
                type="number"
                min={5}
                max={300}
                value={draft.operational_limits.timeout_seconds}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    operational_limits: {
                      ...draft.operational_limits,
                      timeout_seconds: Number(e.target.value) || 5,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
          </div>
        </section>
      ) : null}

      {activeSection === 'scope' ? (
        <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Jurisdiction Scope</h3>
          <div className="flex flex-wrap gap-3 text-xs">
            {(
              [
                ['department_all', 'All jurisdictions mapped to this department'],
                ['selected_jurisdictions', 'Restrict to selected department jurisdictions'],
              ] as Array<[ScopeMode, string]>
            ).map(([mode, label]) => (
              <label key={mode} className="flex items-center gap-2">
                <input
                  type="radio"
                  name="scope-mode"
                  checked={draft.scope_mode === mode}
                  onChange={() =>
                    setDraft({
                      ...draft,
                      scope_mode: mode,
                      jurisdiction_ids: mode === 'department_all' ? [] : draft.jurisdiction_ids,
                    })
                  }
                />
                <span>{label}</span>
              </label>
            ))}
          </div>

          {draft.scope_mode === 'selected_jurisdictions' ? (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {departmentJurisdictions.length > 0 ? (
                departmentJurisdictions.map((jur) => {
                  const checked = draft.jurisdiction_ids.includes(jur.id)
                  return (
                    <label
                      key={jur.id}
                      className="flex items-center gap-2 rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => {
                          const next = e.target.checked
                            ? [...draft.jurisdiction_ids, jur.id]
                            : draft.jurisdiction_ids.filter((id) => id !== jur.id)
                          setDraft({ ...draft, jurisdiction_ids: next })
                        }}
                      />
                      <span>
                        {jur.name}{' '}
                        <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                          ({jur.jurisdiction_code})
                        </span>
                      </span>
                    </label>
                  )
                })
              ) : (
                <p className="text-xs text-rose-700">
                  This department has no mapped jurisdictions in the database. Use &ldquo;All department jurisdictions&rdquo; or map jurisdictions first.
                </p>
              )}
            </div>
          ) : (
            <p className="text-xs text-[var(--ls-muted)]">
              Covers all {departmentJurisdictions.length} jurisdiction(s) mapped to{' '}
              {selectedDept.department_name}.
            </p>
          )}
        </section>
      ) : null}

      {activeSection === 'tools' ? (
        <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <div>
            <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Enabled Capabilities</h3>
            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
              {catalog.capabilities.map((cap) => {
                const checked = draft.enabled_capabilities.includes(cap.capability_id)
                return (
                  <label
                    key={cap.capability_id}
                    className="flex items-start gap-2 rounded border border-[var(--ls-border)] bg-white p-2.5 text-xs"
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => {
                        const next = e.target.checked
                          ? [...draft.enabled_capabilities, cap.capability_id]
                          : draft.enabled_capabilities.filter((id) => id !== cap.capability_id)
                        setDraft({ ...draft, enabled_capabilities: next })
                      }}
                    />
                    <div>
                      <div className="font-medium text-[var(--ls-ink)]">{cap.label}</div>
                      <div className="text-[11px] text-[var(--ls-muted)]">{cap.description}</div>
                    </div>
                  </label>
                )
              })}
            </div>
          </div>

          <div className="border-t border-[var(--ls-border)] pt-3">
            <h3 className="mb-2 text-sm font-semibold text-[var(--ls-ink)]">Department Tool Grants</h3>
            <ToolSelectionCard
              tools={catalog.tools}
              grants={draft.tool_grants}
              approvalTools={draft.escalation_policy.require_human_approval_for}
              onChange={(nextGrants) => setDraft({ ...draft, tool_grants: nextGrants })}
            />
          </div>
        </section>
      ) : null}

      {activeSection === 'connectors' ? (
        <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Connector References & Health State
          </h3>
          <ConnectorBindingsPanel
            bindings={draft.connector_bindings}
            persistedBindings={selectedPersistedEmployee?.connector_bindings}
            onChange={(nextBindings) => setDraft({ ...draft, connector_bindings: nextBindings })}
          />
          <div className="border-t border-[var(--ls-border)] pt-3">
            <DepartmentMailboxAdminPanel
              departmentId={draft.department_id}
              departmentAgentId={selectedPersistedEmployee?.id}
              refreshKey={mailboxRefreshKey}
            />
          </div>
        </section>
      ) : null}

      {activeSection === 'knowledge' ? (
        <AdminKnowledgePanel departmentId={draft.department_id} jurisdictions={departmentJurisdictions} />
      ) : null}

      {activeSection === 'safety' ? (
        <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Approval & Escalation Settings
          </h3>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label htmlFor="esc-mode" className="block text-xs font-medium">
                Approval Mode
              </label>
              <select
                id="esc-mode"
                value={draft.escalation_policy.approval_mode}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    escalation_policy: {
                      ...draft.escalation_policy,
                      approval_mode: e.target.value as ApprovalMode,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              >
                <option value="strict_human_approval">Strict Human Approval</option>
                <option value="low_risk_auto_propose">Low-Risk Auto Propose</option>
              </select>
            </div>
            <div>
              <label htmlFor="esc-role" className="block text-xs font-medium">
                Escalation Target Role
              </label>
              <select
                id="esc-role"
                value={draft.escalation_policy.escalation_role}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    escalation_policy: {
                      ...draft.escalation_policy,
                      escalation_role: e.target.value as EscalationRole,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              >
                <option value="supervisor">Department Supervisor</option>
                <option value="admin">Platform Admin</option>
              </select>
            </div>
            <div>
              <label htmlFor="esc-sla" className="block text-xs font-medium">
                SLA Escalation Window (min)
              </label>
              <input
                id="esc-sla"
                type="number"
                min={5}
                max={1440}
                value={draft.escalation_policy.sla_breach_escalate_minutes}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    escalation_policy: {
                      ...draft.escalation_policy,
                      sla_breach_escalate_minutes: Number(e.target.value) || 60,
                    },
                  })
                }
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              />
            </div>
          </div>

          <div className="rounded border border-slate-300 bg-slate-50 p-3 text-xs text-slate-800">
            <p className="font-semibold">Immutable Platform Policy Locks</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              <li>Auto-closing sensitive grievances: Prohibited (locked false)</li>
              <li>Auto-rejecting citizen grievances: Prohibited (locked false)</li>
              <li>Bypassing human review on sensitive cases: Prohibited (locked false)</li>
            </ul>
          </div>
        </section>
      ) : null}

      {activeSection === 'preview' ? (
        <div className="space-y-4">
          <PromptPreview preview={preview} isValidating={isValidating} />

          <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
            <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Publish Immutable Revision</h3>
            <p className="mt-1 text-xs text-[var(--ls-muted)]">
              Publishing saves the validated draft and creates a permanent immutable snapshot that future department AI runs will pin to.
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <input
                type="text"
                aria-label="Publish change note"
                value={publishNote}
                onChange={(e) => setPublishNote(e.target.value)}
                placeholder="Optional release note (e.g. Enabled Ward 4 GIS read-only grant)"
                className="min-w-[260px] flex-1 rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
              />
              <button
                type="button"
                onClick={() => void onPublish()}
                disabled={isPublishing}
                className="rounded-lg bg-[#8b1e24] px-4 py-2 text-xs font-semibold text-white hover:bg-[#73181d] disabled:opacity-50"
              >
                {isPublishing ? 'Publishing…' : 'Publish Revision'}
              </button>
            </div>
          </section>
        </div>
      ) : null}

      {activeSection === 'revisions' ? (
        <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Published Revision History</h3>
          <RevisionHistoryPanel
            revisions={revisions}
            activeRevisionId={selectedPersistedEmployee?.active_published_revision_id ?? null}
            onRollback={(revId) => void onRollbackRevision(revId)}
            rollingBackId={rollingBackId}
          />
        </section>
      ) : null}

      {activeSection === 'operations' ? (
        <OperationsControlPanel scope="platform_admin" onChanged={onCatalogChanged} />
      ) : null}

      {activeSection === 'departments' ? (
        <DepartmentProvisioningAndSplitPanel
          departments={catalog.departments}
          jurisdictions={catalog.jurisdictions}
          categories={catalog.category_policies}
          templates={templates}
          onCatalogChanged={onCatalogChanged}
        />
      ) : null}
    </>
  )
}
