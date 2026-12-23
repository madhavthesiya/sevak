package com.sevak.api.common;

import java.util.function.Supplier;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;

/**
 * Runs a transaction again, once, if PostgreSQL aborted it to break a deadlock. That is safe because the
 * abort rolled everything back, including an idempotency key. Call it from outside the @Transactional
 * method: inside, the transaction is already dead.
 */
public final class DeadlockRetry {

    private static final Logger log = LoggerFactory.getLogger(DeadlockRetry.class);

    private DeadlockRetry() {}

    public static <T> T run(Supplier<T> transaction) {
        try {
            return transaction.get();
        } catch (DataAccessException ex) {
            if (!PgErrors.DEADLOCK_DETECTED.equals(PgErrors.sqlState(ex))) {
                throw ex;
            }
            log.warn("Deadlock detected; retrying the transaction once");
            return transaction.get();
        }
    }
}
