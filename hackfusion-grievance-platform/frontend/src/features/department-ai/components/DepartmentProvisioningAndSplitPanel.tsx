import React, { useEffect, useState } from 'react'
import {
  applyDepartmentSplit,
  createAdminDepartment,
  fetchDepartmentSplitPlans,
  previewDepartmentSplit,
} from '../api'
import type {
  AgentTemplateSummary,
  CategoryPolicySummary,
  DepartmentReferenceOption,
  DepartmentSplitPlanView,
  JurisdictionReferenceOption,
  WorkItemMigrationDecision,
} from '../types'

interface DepartmentProvisioningAndSplitPanelProps {
  departments: DepartmentReferenceOption[]
  jurisdictions: JurisdictionReferenceOption[]
  categories: CategoryPolicySummary[]
  templates: AgentTemplateSummary[]
  onCatalogChanged: () => Promise<void>
}

export const DepartmentProvisioningAndSplitPanel: React.FC<
  DepartmentProvisioningAndSplitPanelProps
> = ({ departments, jurisdictions, categories, templates, onCatalogChanged }) => {
  // Add Department form state
  const [sourceDeptId, setSourceDeptId] = useState('DEPT-STREETLIGHTS')
  const [deptName, setDeptName] = useState('')
  const [serviceScope, setServiceScope] = useState('')
  const [selectedJurisdictionIds, setSelectedJurisdictionIds] = useState<string[]>([])
  const [catCode, setCatCode] = useState('CAT-STREETLIGHT-OUTAGE')
  const [catName, setCatName] = useState('Streetlight Maintenance')
  const [catSubcategory, setCatSubcategory] = useState('Non-functional Pole Light')
  const [catSlaDays, setCatSlaDays] = useState(5)
  const [provisionTemplateId, setProvisionTemplateId] = useState<string>('')
  const [employeeName, setEmployeeName] = useState('')
  const [autoPublishEmployee, setAutoPublishEmployee] = useState(true)
  const [isCreatingDept, setIsCreatingDept] = useState(false)

  // Split Department wizard state
  const [splitPlans, setSplitPlans] = useState<DepartmentSplitPlanView[]>([])
  const [splitSourceDeptId, setSplitSourceDeptId] = useState<string>(departments[0]?.id ?? '')
  const [successorACode, setSuccessorACode] = useState('DEPT-ROADS-NORTH')
  const [successorAName, setSuccessorAName] = useState('Roads & Bridges — North')
  const [successorAScope, setSuccessorAScope] = useState('Northern arterial roads, culverts, and pothole repair')
  const [successorBCode, setSuccessorBCode] = useState('DEPT-ROADS-SOUTH')
  const [successorBName, setSuccessorBName] = useState('Roads & Bridges — South')
  const [successorBScope, setSuccessorBScope] = useState('Southern arterial roads, drainage crossings, and resurfacing')
  const [effectiveAt, setEffectiveAt] = useState(() => new Date().toISOString().slice(0, 16))
  const [activePlan, setActivePlan] = useState<DepartmentSplitPlanView | null>(null)
  const [decisionsByWorkItem, setDecisionsByWorkItem] = useState<Record<string, WorkItemMigrationDecision>>({})
  const [retireSourceDept, setRetireSourceDept] = useState(true)
  const [isPreviewing, setIsPreviewing] = useState(false)
  const [isApplying, setIsApplying] = useState(false)

  const [error, setError] = useState<string | null>(null)
  const [banner, setBanner] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    if (typeof fetchDepartmentSplitPlans !== 'function') {
      return () => {
        active = false
      }
    }
    Promise.resolve(fetchDepartmentSplitPlans())
      .then((plans) => {
        if (!active || !Array.isArray(plans)) return
        setSplitPlans(plans)
      })
      .catch(() => {
        // Non-blocking: empty plan list if unavailable
      })
    return () => {
      active = false
    }
  }, [])

  const toggleJurisdiction = (id: string) => {
    setSelectedJurisdictionIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    )
  }

  const handleCreateDepartment = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setBanner(null)
    setIsCreatingDept(true)
    try {
      const created = await createAdminDepartment({
        source_department_id: sourceDeptId.trim().toUpperCase(),
        department_name: deptName.trim(),
        service_scope: serviceScope.trim(),
        jurisdiction_type: 'WARD',
        is_exempt_24x7: false,
        existing_jurisdiction_ids: selectedJurisdictionIds,
        new_jurisdictions: [],
        categories:
          catCode.trim() && catName.trim()
            ? [
                {
                  category_id: catCode.trim().toUpperCase(),
                  category_name: catName.trim(),
                  subcategory: catSubcategory.trim() || catName.trim(),
                  default_assignee_label: 'Department Inspector',
                  sla_days: catSlaDays,
                  sensitive: false,
                  identity_hiding: false,
                  default_priority: 'MEDIUM',
                  auto_resolution_allowed: false,
                  policy_note: 'Provisioned via Platform Admin Department Catalogue',
                },
              ]
            : [],
        provision_template_id: provisionTemplateId || null,
        employee_name: employeeName.trim() || null,
        auto_publish_employee: autoPublishEmployee,
      })
      setBanner(
        `Created department ${created.department.department_name} (${created.department.source_department_id}) with ${created.categories.length} category policy and ${created.provisioned_employee ? `employee "${created.provisioned_employee.employee_name}"` : 'no initial employee'}.`,
      )
      setDeptName('')
      setServiceScope('')
      await onCatalogChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to create department.')
    } finally {
      setIsCreatingDept(false)
    }
  }

  const handlePreviewSplit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!splitSourceDeptId) {
      setError('Select a source department to split.')
      return
    }
    setError(null)
    setBanner(null)
    setIsPreviewing(true)
    try {
      const sourceCategories = categories.filter(
        (c) => c.responsible_department_id === splitSourceDeptId,
      )
      const routingRules = sourceCategories.map((cat, idx) => ({
        category_id: cat.category_id,
        target_source_department_id:
          idx % 2 === 0 ? successorACode.trim().toUpperCase() : successorBCode.trim().toUpperCase(),
      }))
      const sourceDept = departments.find((d) => d.id === splitSourceDeptId)
      const sharedJurisdictions = sourceDept?.jurisdiction_ids ?? []

      const plan = await previewDepartmentSplit({
        source_department_id: splitSourceDeptId,
        effective_at: new Date(effectiveAt).toISOString(),
        successors: [
          {
            source_department_id: successorACode.trim().toUpperCase(),
            department_name: successorAName.trim(),
            service_scope: successorAScope.trim(),
            jurisdiction_ids: sharedJurisdictions,
            template_id: provisionTemplateId || null,
            employee_name: `${successorAName.trim()} AI Coordinator`,
          },
          {
            source_department_id: successorBCode.trim().toUpperCase(),
            department_name: successorBName.trim(),
            service_scope: successorBScope.trim(),
            jurisdiction_ids: sharedJurisdictions,
            template_id: provisionTemplateId || null,
            employee_name: `${successorBName.trim()} AI Coordinator`,
          },
        ],
        routing_rules: routingRules,
        work_decisions: [],
      })
      setActivePlan(plan)

      const initialDecisions: Record<string, WorkItemMigrationDecision> = {}
      for (const item of plan.open_work_inventory.items ?? []) {
        initialDecisions[item.work_item_id] = {
          work_item_id: item.work_item_id,
          action: item.is_running ? 'keep_pinned_on_source' : 'migrate_to_successor',
          target_source_department_id: item.is_running
            ? null
            : successorACode.trim().toUpperCase(),
        }
      }
      setDecisionsByWorkItem(initialDecisions)

      if (typeof fetchDepartmentSplitPlans === 'function') {
        const updatedPlans = await fetchDepartmentSplitPlans()
        if (Array.isArray(updatedPlans)) setSplitPlans(updatedPlans)
      }
      setBanner(
        `Previewed split plan v${plan.plan_version}: ${plan.open_work_inventory.open_count ?? 0} open work items, ${plan.conflicts.length} conflicts detected.`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to preview department split.')
    } finally {
      setIsPreviewing(false)
    }
  }

  const handleApplySplit = async () => {
    if (!activePlan) return
    setError(null)
    setBanner(null)
    setIsApplying(true)
    try {
      const applied = await applyDepartmentSplit(activePlan.id, {
        expected_plan_version: activePlan.plan_version,
        idempotency_key: `ui-split-${activePlan.id}-v${activePlan.plan_version}`,
        work_decisions: Object.values(decisionsByWorkItem),
        retire_source_department: retireSourceDept,
      })
      setActivePlan(applied)
      setBanner(
        `Applied department split (${applied.plan_status}). Future complaints at/after ${new Date(applied.effective_at).toLocaleString()} route via effective-dated successor rules while historical grievances remain preserved.`,
      )
      await onCatalogChanged()
      if (typeof fetchDepartmentSplitPlans === 'function') {
        const updatedPlans = await fetchDepartmentSplitPlans()
        if (Array.isArray(updatedPlans)) setSplitPlans(updatedPlans)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to apply department split.')
    } finally {
      setIsApplying(false)
    }
  }

  return (
    <div className="space-y-5">
      {error ? (
        <div
          role="alert"
          className="rounded border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-900"
        >
          {error}
        </div>
      ) : null}

      {banner ? (
        <div className="rounded border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
          {banner}
        </div>
      ) : null}

      {/* Add New Department Without Code Changes */}
      <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-sm">
        <div className="border-b border-[var(--ls-border)] pb-3">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-600">
            Zero-Code Department Provisioning
          </p>
          <h3 className="text-base font-semibold text-[#14213d]">
            Add New Department &amp; AI Employee
          </h3>
          <p className="mt-0.5 text-xs text-slate-600">
            Register a department, bind jurisdictions and category policies, and optionally clone + publish its AI employee from a template.
          </p>
        </div>

        <form onSubmit={(e) => void handleCreateDepartment(e)} className="mt-4 space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label
                htmlFor="new-dept-code"
                className="block text-xs font-medium text-[#14213d]"
              >
                Department Code
              </label>
              <input
                id="new-dept-code"
                type="text"
                required
                value={sourceDeptId}
                onChange={(e) => setSourceDeptId(e.target.value)}
                placeholder="DEPT-STREETLIGHTS"
                className="mt-1 w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="new-dept-name"
                className="block text-xs font-medium text-[#14213d]"
              >
                Department Name
              </label>
              <input
                id="new-dept-name"
                type="text"
                required
                value={deptName}
                onChange={(e) => setDeptName(e.target.value)}
                placeholder="Urban Streetlight & Illumination"
                className="mt-1 w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="new-dept-template"
                className="block text-xs font-medium text-[#14213d]"
              >
                AI Employee Template (Optional)
              </label>
              <select
                id="new-dept-template"
                value={provisionTemplateId}
                onChange={(e) => setProvisionTemplateId(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
              >
                <option value="">No initial employee</option>
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.display_name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label
              htmlFor="new-dept-scope"
              className="block text-xs font-medium text-[#14213d]"
            >
              Service Scope Description
            </label>
            <input
              id="new-dept-scope"
              type="text"
              required
              value={serviceScope}
              onChange={(e) => setServiceScope(e.target.value)}
              placeholder="Civic pole lights, junction timer boxes, and dark-spot street repairs"
              className="mt-1 w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
            />
          </div>

          {jurisdictions.length > 0 ? (
            <div>
              <span className="block text-xs font-medium text-[#14213d]">
                Jurisdiction Coverage
              </span>
              <div className="mt-1.5 flex flex-wrap gap-2">
                {jurisdictions.slice(0, 12).map((j) => (
                  <label
                    key={j.id}
                    className="inline-flex items-center gap-1.5 rounded border border-[var(--ls-border)] bg-slate-50 px-2 py-1 text-xs"
                  >
                    <input
                      type="checkbox"
                      checked={selectedJurisdictionIds.includes(j.id)}
                      onChange={() => toggleJurisdiction(j.id)}
                    />
                    <span>{j.name}</span>
                  </label>
                ))}
              </div>
            </div>
          ) : null}

          <div className="grid grid-cols-1 gap-3 rounded border border-slate-200 bg-slate-50 p-3 sm:grid-cols-4">
            <div>
              <label
                htmlFor="new-cat-code"
                className="block text-[11px] font-medium text-slate-700"
              >
                Initial Category Code
              </label>
              <input
                id="new-cat-code"
                type="text"
                value={catCode}
                onChange={(e) => setCatCode(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="new-cat-name"
                className="block text-[11px] font-medium text-slate-700"
              >
                Category Name
              </label>
              <input
                id="new-cat-name"
                type="text"
                value={catName}
                onChange={(e) => setCatName(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="new-cat-sub"
                className="block text-[11px] font-medium text-slate-700"
              >
                Subcategory
              </label>
              <input
                id="new-cat-sub"
                type="text"
                value={catSubcategory}
                onChange={(e) => setCatSubcategory(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="new-cat-sla"
                className="block text-[11px] font-medium text-slate-700"
              >
                SLA Days
              </label>
              <input
                id="new-cat-sla"
                type="number"
                min={1}
                max={90}
                value={catSlaDays}
                onChange={(e) => setCatSlaDays(Number(e.target.value) || 7)}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs tabular-nums"
              />
            </div>
          </div>

          {provisionTemplateId ? (
            <div className="flex flex-wrap items-center gap-4">
              <div className="min-w-[220px] flex-1">
                <label
                  htmlFor="new-dept-emp-name"
                  className="block text-xs font-medium text-[#14213d]"
                >
                  Provisioned Employee Name
                </label>
                <input
                  id="new-dept-emp-name"
                  type="text"
                  value={employeeName}
                  onChange={(e) => setEmployeeName(e.target.value)}
                  placeholder="Streetlight Operations AI Coordinator"
                  className="mt-1 w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                />
              </div>
              <label className="mt-5 inline-flex items-center gap-2 text-xs text-[#14213d]">
                <input
                  type="checkbox"
                  checked={autoPublishEmployee}
                  onChange={(e) => setAutoPublishEmployee(e.target.checked)}
                />
                <span>Publish initial immutable revision immediately</span>
              </label>
            </div>
          ) : null}

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={isCreatingDept}
              className="rounded-lg bg-[#14213d] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1e2f56] disabled:opacity-50"
            >
              {isCreatingDept ? 'Provisioning…' : 'Create Department'}
            </button>
          </div>
        </form>
      </section>

      {/* Department Split Wizard */}
      <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-sm">
        <div className="border-b border-[var(--ls-border)] pb-3">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-600">
            Reviewed Organizational Transition
          </p>
          <h3 className="text-base font-semibold text-[#14213d]">
            Split Department Workflow (Preview &amp; Atomic Apply)
          </h3>
          <p className="mt-0.5 text-xs text-slate-600">
            Preview inspects open queued/running/approval-blocked work items and detects unmapped categories or running conflicts before installing effective-dated routing rules.
          </p>
        </div>

        <form onSubmit={(e) => void handlePreviewSplit(e)} className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label
                htmlFor="split-source-dept"
                className="block text-xs font-medium text-[#14213d]"
              >
                Source Department to Split
              </label>
              <select
                id="split-source-dept"
                value={splitSourceDeptId}
                onChange={(e) => setSplitSourceDeptId(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
              >
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.department_name} ({d.source_department_id})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label
                htmlFor="split-effective-at"
                className="block text-xs font-medium text-[#14213d]"
              >
                Effective Date / Time
              </label>
              <input
                id="split-effective-at"
                type="datetime-local"
                value={effectiveAt}
                onChange={(e) => setEffectiveAt(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
              <p className="text-xs font-semibold text-[#14213d]">Successor Department A</p>
              <input
                type="text"
                aria-label="Successor A code"
                value={successorACode}
                onChange={(e) => setSuccessorACode(e.target.value)}
                className="w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
              <input
                type="text"
                aria-label="Successor A name"
                value={successorAName}
                onChange={(e) => setSuccessorAName(e.target.value)}
                className="w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
              <input
                type="text"
                aria-label="Successor A scope"
                value={successorAScope}
                onChange={(e) => setSuccessorAScope(e.target.value)}
                className="w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
            </div>

            <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
              <p className="text-xs font-semibold text-[#14213d]">Successor Department B</p>
              <input
                type="text"
                aria-label="Successor B code"
                value={successorBCode}
                onChange={(e) => setSuccessorBCode(e.target.value)}
                className="w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
              <input
                type="text"
                aria-label="Successor B name"
                value={successorBName}
                onChange={(e) => setSuccessorBName(e.target.value)}
                className="w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
              <input
                type="text"
                aria-label="Successor B scope"
                value={successorBScope}
                onChange={(e) => setSuccessorBScope(e.target.value)}
                className="w-full rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
              />
            </div>
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={isPreviewing}
              className="rounded-lg border border-[#14213d] bg-white px-4 py-2 text-xs font-semibold text-[#14213d] hover:bg-slate-50 disabled:opacity-50"
            >
              {isPreviewing ? 'Analyzing Split…' : 'Preview Split Impact'}
            </button>
          </div>
        </form>

        {activePlan ? (
          <div className="space-y-3 rounded-lg border border-slate-300 bg-slate-50 p-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <span className="font-semibold text-[#14213d]">
                  Split Plan v{activePlan.plan_version}
                </span>{' '}
                <span className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[10px] font-semibold uppercase">
                  {activePlan.plan_status}
                </span>
              </div>
              <span className="text-slate-600 tabular-nums">
                Open Work: {activePlan.open_work_inventory.open_count ?? 0} (Queued{' '}
                {activePlan.open_work_inventory.queued_count ?? 0} · Running{' '}
                {activePlan.open_work_inventory.running_count ?? 0})
              </span>
            </div>

            {activePlan.conflicts.length > 0 ? (
              <div className="space-y-1">
                <p className="font-semibold text-[#14213d]">Detected Conflicts &amp; Warnings</p>
                {activePlan.conflicts.map((c, idx) => (
                  <div
                    key={`${c.code}-${idx}`}
                    className={`rounded border px-2.5 py-1.5 ${
                      c.severity === 'error'
                        ? 'border-rose-300 bg-rose-50 text-rose-900'
                        : 'border-amber-300 bg-amber-50 text-amber-900'
                    }`}
                  >
                    <strong>[{c.code}]</strong> {c.message}
                  </div>
                ))}
              </div>
            ) : null}

            {(activePlan.open_work_inventory.items ?? []).length > 0 ? (
              <div className="space-y-2">
                <p className="font-semibold text-[#14213d]">Open Work Migration Decisions</p>
                {(activePlan.open_work_inventory.items ?? []).map((wi) => {
                  const decision = decisionsByWorkItem[wi.work_item_id]
                  return (
                    <div
                      key={wi.work_item_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-white px-3 py-2"
                    >
                      <span>
                        <span className="font-mono">{wi.work_item_id.slice(0, 8)}</span> · {wi.status}
                      </span>
                      <div className="flex items-center gap-2">
                        <select
                          aria-label={`Migration action for ${wi.work_item_id}`}
                          value={decision?.action ?? 'keep_pinned_on_source'}
                          disabled={wi.is_running}
                          onChange={(e) =>
                            setDecisionsByWorkItem((prev) => ({
                              ...prev,
                              [wi.work_item_id]: {
                                work_item_id: wi.work_item_id,
                                action: e.target.value as WorkItemMigrationDecision['action'],
                                target_source_department_id:
                                  e.target.value === 'migrate_to_successor'
                                    ? successorACode.trim().toUpperCase()
                                    : null,
                              },
                            }))
                          }
                          className="rounded border border-[var(--ls-border)] bg-white px-2 py-1 text-xs"
                        >
                          <option value="keep_pinned_on_source">Keep pinned on source</option>
                          <option value="migrate_to_successor">Migrate to successor</option>
                          <option value="cancel">Cancel</option>
                        </select>
                      </div>
                    </div>
                  )
                })}
              </div>
            ) : null}

            {activePlan.plan_status !== 'APPLIED' ? (
              <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
                <label className="inline-flex items-center gap-2 text-xs text-[#14213d]">
                  <input
                    type="checkbox"
                    checked={retireSourceDept}
                    onChange={(e) => setRetireSourceDept(e.target.checked)}
                  />
                  <span>Retire source department for new routing once split is applied</span>
                </label>
                <button
                  type="button"
                  disabled={
                    isApplying || activePlan.conflicts.some((c) => c.severity === 'error')
                  }
                  onClick={() => void handleApplySplit()}
                  className="rounded-lg bg-[#8b1e24] px-4 py-2 text-xs font-semibold text-white hover:bg-[#73181d] disabled:opacity-50"
                >
                  {isApplying ? 'Applying Split…' : 'Apply Reviewed Split'}
                </button>
              </div>
            ) : null}
          </div>
        ) : null}

        {splitPlans.length > 0 ? (
          <div className="border-t border-slate-200 pt-3">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-700">
              Saved Split Plans ({splitPlans.length})
            </h4>
            <ul className="mt-1.5 space-y-1 text-xs text-slate-600">
              {splitPlans.slice(0, 5).map((p) => (
                <li key={p.id} className="flex items-center justify-between gap-2">
                  <span>
                    {p.source_department_name ?? p.source_department_id} →{' '}
                    {p.successors.map((s) => s.source_department_id).join(', ')} ({p.plan_status})
                  </span>
                  <span className="tabular-nums">v{p.plan_version}</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>
    </div>
  )
}
