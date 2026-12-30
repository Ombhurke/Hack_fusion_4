-- Drop empty duplicate contractor registry tables superseded by canonical app.field_contacts.
-- Verified prior to execution:
--   app.v4_contractor_contracts: 0 rows, 0 inbound FKs
--   app.v4_contractor_providers: 0 rows, only referenced by v4_contractor_contracts
--   app.v4_directory_import_batches: 0 rows, 0 inbound FKs, 0 Python callers
-- Preserves app.field_contacts and all 9 foreign keys referencing it.

BEGIN;

DROP TABLE IF EXISTS app.v4_contractor_contracts;
DROP TABLE IF EXISTS app.v4_contractor_providers;
DROP TABLE IF EXISTS app.v4_directory_import_batches;

COMMIT;
