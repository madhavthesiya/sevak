package com.sevak.api.customer;

import com.sevak.api.customer.dto.BookingHeader;
import com.sevak.api.customer.dto.BookingLine;
import com.sevak.api.customer.dto.BookingMove;
import com.sevak.api.customer.dto.BookingSummary;
import com.sevak.api.customer.dto.NewAddressRequest;
import com.sevak.api.customer.dto.PaymentRecord;
import com.sevak.api.customer.dto.SavedAddress;
import com.sevak.api.customer.dto.SpendingSummary;
import com.sevak.api.customer.dto.StatusChange;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

@Repository
public class CustomerRepository {

    public static final String BOOKINGS_SQL = """
                        SELECT b.booking_id, u.full_name AS provider_name, b.scheduled_start, b.scheduled_end,
                               b.status, b.total_amount,
                   (SELECT STRING_AGG(s.service_name, ', ' ORDER BY bi.item_no)
                     FROM booking_items bi
                     JOIN services s ON s.service_id = bi.service_id
                     WHERE bi.booking_id = b.booking_id) AS services
                        FROM bookings b
                        JOIN service_providers sp ON sp.provider_id = b.provider_id
                        JOIN users u ON u.user_id = sp.user_id
                        WHERE b.customer_id = :id
                        ORDER BY b.scheduled_start DESC, b.booking_id DESC
                        LIMIT :limit OFFSET :offset
                        """;

    public static final String BOOKING_HEADER_SQL = """
                        SELECT b.booking_id, b.provider_id, u.full_name AS provider_name, b.scheduled_start, b.scheduled_end,
                               b.status, b.subtotal, b.discount, b.total_amount, c.code AS coupon_code,
                               b.special_instructions, ca.house_no, loc.street, ar.area_name, ci.city_name,
                               pay.status AS payment_status,
                               EXISTS (SELECT 1 FROM provider_reviews pr WHERE pr.booking_id = b.booking_id) AS reviewed
                        FROM bookings b
                        JOIN service_providers sp   ON sp.provider_id = b.provider_id
                        JOIN users u                ON u.user_id = sp.user_id
                        JOIN customer_addresses ca  ON ca.customer_id = b.customer_id AND ca.location_id = b.location_id
                        JOIN locations loc          ON loc.location_id = b.location_id
                        JOIN areas ar               ON ar.area_id = loc.area_id
                        JOIN cities ci              ON ci.city_id = ar.city_id
                        LEFT JOIN coupons c         ON c.coupon_id = b.coupon_id
                        LEFT JOIN LATERAL (
                            SELECT status FROM payments
                            WHERE booking_id = b.booking_id
                            ORDER BY created_at DESC, payment_id DESC
                            LIMIT 1
                        ) pay ON TRUE
                        WHERE b.booking_id = :booking AND b.customer_id = :customer
                        """;

    public static final String TIMELINE_SQL = """
                        SELECT old_status, new_status, changed_at, remarks
                        FROM booking_status_log
                        WHERE booking_id = :id
                        ORDER BY log_id
                        """;

    /**
     * Totals only this customer's payments. The first version totalled every payment in the database and then
     * kept this customer's: 1.6 s a page at 1M bookings, found while measuring row-level security (Phase 8).
     */
    public static final String SPENDING_SQL = """
                        WITH mine AS (
                            SELECT booking_id, status, total_amount FROM bookings WHERE customer_id = :id
                        ),
                        paid AS (
                            SELECT p.booking_id,
                                   COALESCE(SUM(p.amount) FILTER (WHERE p.status = 'success'), 0)  AS paid,
                                   COALESCE(SUM(p.amount) FILTER (WHERE p.status = 'refunded'), 0) AS refunded
                            FROM payments p
                            JOIN mine m ON m.booking_id = p.booking_id
                            GROUP BY p.booking_id
                        )
                        SELECT
                            COUNT(*)                                       AS total_bookings,
                            COUNT(*) FILTER (WHERE b.status = 'completed') AS completed,
                            COUNT(*) FILTER (WHERE b.status = 'cancelled') AS cancelled,
                            COUNT(*) FILTER (WHERE b.status IN ('pending', 'confirmed', 'in_progress')) AS pending,
                            COALESCE(SUM(p.paid), 0)                       AS paid,
                            COALESCE(SUM(b.total_amount) FILTER (
                                WHERE b.status IN ('pending', 'confirmed', 'in_progress')
                                  AND COALESCE(p.paid, 0) = 0), 0)         AS upcoming,
                            COALESCE(SUM(p.refunded), 0)                   AS refunded
                        FROM mine b
                        LEFT JOIN paid p ON p.booking_id = b.booking_id
                        """;

    public static final String ADDRESSES_SQL = """
                        SELECT loc.location_id, ca.label, ca.house_no, loc.street, loc.landmark,
                               ar.area_name, ar.pincode, ci.city_name
                        FROM customer_addresses ca
                        JOIN locations loc ON loc.location_id = ca.location_id
                        JOIN areas ar      ON ar.area_id = loc.area_id
                        JOIN cities ci     ON ci.city_id = ar.city_id
                        WHERE ca.customer_id = :id AND ca.is_active
                        ORDER BY ca.label, loc.location_id
                        """;

    private final JdbcClient jdbc;

    public CustomerRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public List<BookingSummary> findBookings(int customerId, int limit, long offset) {
        return jdbc.sql(BOOKINGS_SQL)
                .param("id", customerId)
                .param("limit", limit)
                .param("offset", offset)
                .query(BookingSummary.class)
                .list();
    }

    public long countBookings(int customerId) {
        return jdbc.sql("SELECT COUNT(*) FROM bookings WHERE customer_id = :id")
                .param("id", customerId)
                .query(Long.class)
                .single();
    }

    /** Filters on the customer as well, so a customer can only read their own booking. */
    public Optional<BookingHeader> findBookingHeader(int customerId, int bookingId) {
        return jdbc.sql(BOOKING_HEADER_SQL)
                .param("booking", bookingId)
                .param("customer", customerId)
                .query(BookingHeader.class)
                .optional();
    }

    public List<BookingLine> findBookingLines(int bookingId) {
        return jdbc.sql("""
                        SELECT bi.item_no, s.service_name, sv.variant_name, bi.quantity, bi.unit_price,
                               bi.quantity * bi.unit_price AS line_total
                        FROM booking_items bi
                        JOIN services s ON s.service_id = bi.service_id
                        LEFT JOIN service_variants sv ON sv.variant_id = bi.variant_id
                        WHERE bi.booking_id = :id
                        ORDER BY bi.item_no
                        """).param("id", bookingId).query(BookingLine.class).list();
    }

    public List<StatusChange> findTimeline(int bookingId) {
        return jdbc.sql(TIMELINE_SQL)
                .param("id", bookingId)
                .query(StatusChange.class)
                .list();
    }

    public List<BookingMove> findMoves(int bookingId) {
        return jdbc.sql("""
                        SELECT old_start, new_start, changed_at
                        FROM booking_reschedules
                        WHERE booking_id = :id
                        ORDER BY move_id
                        """).param("id", bookingId).query(BookingMove.class).list();
    }

    public List<PaymentRecord> findPayments(int customerId, int limit, long offset) {
        return jdbc.sql("""
                        SELECT b.booking_id, p.payment_method, p.status, p.amount, p.gateway_ref, p.paid_at,
                               p.failure_reason
                        FROM payments p
                        JOIN bookings b ON b.booking_id = p.booking_id
                        WHERE b.customer_id = :id
                        ORDER BY p.paid_at DESC NULLS LAST, p.payment_id DESC
                        LIMIT :limit OFFSET :offset
                        """)
                .param("id", customerId)
                .param("limit", limit)
                .param("offset", offset)
                .query(PaymentRecord.class)
                .list();
    }

    public long countPayments(int customerId) {
        return jdbc.sql("""
                        SELECT COUNT(*) FROM payments p
                        JOIN bookings b ON b.booking_id = p.booking_id
                        WHERE b.customer_id = :id
                        """).param("id", customerId).query(Long.class).single();
    }

    public SpendingSummary findSpending(int customerId) {
        return jdbc.sql(SPENDING_SQL)
                .param("id", customerId)
                .query(SpendingSummary.class)
                .single();
    }

    public List<SavedAddress> findAddresses(int customerId) {
        return jdbc.sql(ADDRESSES_SQL)
                .param("id", customerId)
                .query(SavedAddress.class)
                .list();
    }

    /** One row per physical point: two flats in one building share it. */
    public int upsertLocation(NewAddressRequest request) {
        Map<String, Object> params = new HashMap<>();
        params.put("area", request.areaId());
        params.put("street", request.street());
        params.put("landmark", request.landmark());
        params.put("lat", request.latitude());
        params.put("lng", request.longitude());
        return jdbc.sql("""
                        INSERT INTO locations (area_id, street, landmark, latitude, longitude)
                        VALUES (:area, :street, :landmark, :lat, :lng)
                        ON CONFLICT (latitude, longitude) DO UPDATE SET latitude = EXCLUDED.latitude
                        RETURNING location_id
                        """).params(params).query(Integer.class).single();
    }

    public void upsertAddress(int customerId, int locationId, String label, String houseNo) {
        Map<String, Object> params = new HashMap<>();
        params.put("customer", customerId);
        params.put("location", locationId);
        params.put("label", label);
        params.put("house", houseNo);
        jdbc.sql("""
                        INSERT INTO customer_addresses (customer_id, location_id, label, house_no)
                        VALUES (:customer, :location, :label, :house)
                        ON CONFLICT (customer_id, location_id)
                        DO UPDATE SET label = EXCLUDED.label, house_no = EXCLUDED.house_no, is_active = TRUE
                        """).params(params).update();
    }

    public int deactivateAddress(int customerId, int locationId) {
        return jdbc.sql("""
                        UPDATE customer_addresses SET is_active = FALSE
                        WHERE customer_id = :customer AND location_id = :location AND is_active
                        """)
                .param("customer", customerId)
                .param("location", locationId)
                .update();
    }
}
