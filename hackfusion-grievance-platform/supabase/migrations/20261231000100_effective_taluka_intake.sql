-- Apply the current local override after trg_enforce_grievance_category_policy
-- restores the category defaults. RLS checks the same derived department.
CREATE OR REPLACE FUNCTION app.set_grievance_local_policy()
RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
    master app.category_master%ROWTYPE;
    local_rule app.policy_local_rules%ROWTYPE;
BEGIN
    SELECT * INTO STRICT master FROM app.category_master WHERE category_id = NEW.category_id;
    SELECT * INTO local_rule FROM app.policy_local_rules
    WHERE category_id = NEW.category_id AND policy_version = master.policy_version
      AND jurisdiction_id = NEW.jurisdiction_id;

    NEW.department_id := COALESCE(local_rule.department_id, master.responsible_department_id);
    NEW.policy_version := master.policy_version;
    NEW.auto_resolution_allowed := master.auto_resolution_allowed
        AND NOT COALESCE(local_rule.require_review, false);
    NEW.requires_human_review := NEW.requires_human_review OR NOT NEW.auto_resolution_allowed
        OR master.sensitive OR master.identity_hiding OR NEW.priority = 'CRITICAL';
    NEW.evidence_mode := master.evidence_mode;
    NEW.escalation_supervisor_hours := master.escalation_supervisor_hours;
    NEW.escalation_senior_hours := master.escalation_senior_hours;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_grievances_effective_local_policy
BEFORE INSERT ON app.grievances
FOR EACH ROW EXECUTE FUNCTION app.set_grievance_local_policy();

ALTER POLICY grievances_citizen_insert ON app.grievances
WITH CHECK (
    citizen_user_id = app.current_actor_id()
    AND assigned_officer_id IS NULL AND status IN ('DRAFT', 'SUBMITTED')
    AND EXISTS (
        SELECT 1 FROM app.category_master cm
        LEFT JOIN app.policy_local_rules lr
          ON lr.category_id = cm.category_id AND lr.policy_version = cm.policy_version
         AND lr.jurisdiction_id = grievances.jurisdiction_id
        WHERE cm.category_id = grievances.category_id
          AND COALESCE(lr.department_id, cm.responsible_department_id) = grievances.department_id
          AND cm.default_priority = grievances.priority
          AND cm.sensitive = grievances.is_sensitive
          AND cm.identity_hiding = grievances.identity_hiding
          AND (cm.auto_resolution_allowed AND NOT COALESCE(lr.require_review, false))
              = grievances.auto_resolution_allowed
    )
);
