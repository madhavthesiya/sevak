-- A customer can move a booking to another free time. Each move is one row here, written only by
-- fn_reschedule_booking (R__1_functions.sql), so the history can't be forged or skipped.
--
-- The end times and the customer aren't stored: a booking's length and its customer never change, so
-- both follow from booking_id, and repeating them here would break BCNF.
CREATE TABLE booking_reschedules (
    move_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    booking_id INT         NOT NULL REFERENCES bookings (booking_id) ON DELETE CASCADE,
    old_start  TIMESTAMPTZ NOT NULL,
    new_start  TIMESTAMPTZ NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT chk_reschedule_moves CHECK (new_start <> old_start)
);
CREATE INDEX idx_reschedules_booking ON booking_reschedules (booking_id, move_id);

-- Whoever can see the booking can see its moves. Nobody but the function can write them.
GRANT SELECT ON booking_reschedules TO sevak_app;
ALTER TABLE booking_reschedules ENABLE ROW LEVEL SECURITY;
ALTER TABLE booking_reschedules FORCE ROW LEVEL SECURITY;
CREATE POLICY booking_reschedules_read ON booking_reschedules FOR SELECT
    USING (EXISTS (SELECT 1 FROM bookings b WHERE b.booking_id = booking_reschedules.booking_id));
