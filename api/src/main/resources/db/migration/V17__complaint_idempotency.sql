-- A retried complaint must not be filed twice, so an idempotency key can now stand for a complaint as well as a
-- booking. The request hash names the operation, so one key can't be used for both.
ALTER TABLE idempotency_keys
    ADD COLUMN complaint_id INT REFERENCES complaints (complaint_id) ON DELETE CASCADE,
    ADD CONSTRAINT chk_key_one_result CHECK (booking_id IS NULL OR complaint_id IS NULL);

-- For the cascade: without it, deleting a complaint would read every key.
CREATE INDEX idx_idempotency_complaint ON idempotency_keys (complaint_id) WHERE complaint_id IS NOT NULL;
