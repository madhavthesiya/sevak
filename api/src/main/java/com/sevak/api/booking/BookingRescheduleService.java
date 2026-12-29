package com.sevak.api.booking;

import com.sevak.api.auth.CurrentUser;
import com.sevak.api.booking.dto.BookingCreated;
import com.sevak.api.booking.dto.BookingMoved;
import com.sevak.api.booking.dto.RescheduleRequest;
import com.sevak.api.common.ConflictException;
import com.sevak.api.common.NotFoundException;
import com.sevak.api.common.PgErrors;
import com.sevak.api.provider.ProviderRepository;
import com.sevak.api.provider.dto.FreeSlot;
import java.time.Duration;
import java.time.LocalDate;
import java.util.List;
import java.util.OptionalInt;
import org.springframework.dao.DataAccessException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Moving a booking to another time. fn_reschedule_booking checks the rules; this class calls it safely. */
@Service
public class BookingRescheduleService {

    private final BookingRepository repo;
    private final ProviderRepository providers;
    private final IdempotencyKeys keys;

    public BookingRescheduleService(BookingRepository repo, ProviderRepository providers, IdempotencyKeys keys) {
        this.repo = repo;
        this.providers = providers;
        this.keys = keys;
    }

    /** A repeat of the same request changes nothing and returns the booking as it is now. */
    @Transactional
    public BookingMoved move(CurrentUser customer, int bookingId, RescheduleRequest request, String idempotencyKey) {
        String text = "reschedule %d %s %s"
                .formatted(
                        bookingId,
                        request.newStart().toInstant(),
                        request.expectedStart().toInstant());
        OptionalInt earlier = keys.claim(customer.userId(), idempotencyKey, text);
        if (earlier.isEmpty()) {
            try {
                repo.reschedule(bookingId, request.newStart(), request.expectedStart());
            } catch (DataAccessException ex) {
                if (PgErrors.EXCLUSION_VIOLATION.equals(PgErrors.sqlState(ex))) {
                    throw new ConflictException("slot-taken", "That time slot has just been taken");
                }
                throw BookingService.translate(ex, bookingId);
            }
            keys.attach(customer.userId(), idempotencyKey, bookingId);
        }
        BookingCreated booking = repo.findCreated(bookingId);
        return new BookingMoved(bookingId, booking.status(), booking.scheduledStart(), booking.scheduledEnd());
    }

    /** Free start times for this booking's own length. Its current time doesn't count as busy. */
    @Transactional(readOnly = true)
    public List<FreeSlot> freeSlots(CurrentUser customer, int bookingId, LocalDate from, int days) {
        int providerId = repo.findParties(bookingId)
                .filter(booking -> booking.customerId() == customer.profileId())
                .orElseThrow(() -> new NotFoundException("Booking " + bookingId + " not found"))
                .providerId();
        BookingCreated booking = repo.findCreated(bookingId);
        if (!"pending".equals(booking.status()) && !"confirmed".equals(booking.status())) {
            throw new ConflictException("Only a pending or confirmed booking can be moved");
        }
        int minutes = (int) Duration.between(booking.scheduledStart(), booking.scheduledEnd())
                .toMinutes();
        return providers.findSlotsForMove(providerId, from, days, minutes, booking.scheduledStart());
    }
}
