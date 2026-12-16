-- READ-ONLY diagnostic (A2): INVITED users with no durable onboarding record. Run by an operator against a database they are
-- authorized to read; this repository never connects to one. Re-invite the listed users (no backfill, no grace rule).
SELECT u.tenant_id, u.id AS user_id, u.email, u.created_at
FROM sbam.users u
WHERE u.status = 'INVITED' AND u.deleted_at IS NULL
  AND NOT EXISTS (SELECT 1 FROM sbam.invitations i
                   WHERE i.tenant_id = u.tenant_id AND lower(i.email) = lower(u.email) AND i.deleted_at IS NULL
                     AND (i.state = 'ACCEPTED' OR (i.state = 'PENDING' AND i.expires_at > now())))
  AND NOT EXISTS (SELECT 1 FROM sbam.identity_provisioning_operations o
                   WHERE o.tenant_id = u.tenant_id AND o.source_kind = 'INVITATION' AND o.idp_subject = u.keycloak_sub
                     AND o.checkpoint IN ('ACTIVE', 'COMPLETE') AND o.deleted_at IS NULL)
ORDER BY u.tenant_id, u.created_at;
