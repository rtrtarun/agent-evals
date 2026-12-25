-- M3.4 Synthetic case drafts (PL17).
--
-- A tenant may set a "model" integration: the provider, the model and its API key, for
-- synthetic drafts. The key is encrypted like the other secrets; the summary holds only
-- the provider and the model.

ALTER TABLE tenant_secrets DROP CONSTRAINT tenant_secrets_name_check;
ALTER TABLE tenant_secrets ADD CONSTRAINT tenant_secrets_name_check
    CHECK (name IN ('langfuse', 'github', 'model'));
