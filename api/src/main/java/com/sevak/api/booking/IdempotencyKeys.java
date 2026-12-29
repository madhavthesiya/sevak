package com.sevak.api.booking;

import com.sevak.api.booking.dto.IdempotencyRecord;
import com.sevak.api.common.ConflictException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.OptionalInt;
import org.springframework.stereotype.Component;

/**
 * Makes a retried request safe. Claim the key, do the work and attach its result, all in one transaction:
 * a second request with the same key waits for the first, then gets that result instead of doing the work again.
 * If the work fails, the claim is rolled back with it, so the key can be used again.
 */
@Component
class IdempotencyKeys {

    private final BookingRepository repo;

    IdempotencyKeys(BookingRepository repo) {
        this.repo = repo;
    }

    /**
     * Returns the booking or complaint an earlier request with this key worked on, or empty if this is the first.
     * The request text must name the operation, so one key can't stand for two different ones.
     */
    OptionalInt claim(int userId, String key, String request) {
        String hash = sha256(request);
        if (key == null || repo.claimIdempotencyKey(userId, key, hash)) {
            return OptionalInt.empty();
        }
        IdempotencyRecord earlier = repo.findIdempotencyKey(userId, key);
        if (!earlier.requestHash().equals(hash)) {
            throw new ConflictException(
                    "idempotency-conflict", "This Idempotency-Key was used for a different request");
        }
        return OptionalInt.of(earlier.complaintId() != null ? earlier.complaintId() : earlier.bookingId());
    }

    void attach(int userId, String key, int bookingId) {
        if (key != null) {
            repo.attachBookingToKey(userId, key, bookingId);
        }
    }

    void attachComplaint(int userId, String key, int complaintId) {
        if (key != null) {
            repo.attachComplaintToKey(userId, key, complaintId);
        }
    }

    private static String sha256(String text) {
        try {
            return HexFormat.of()
                    .formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
