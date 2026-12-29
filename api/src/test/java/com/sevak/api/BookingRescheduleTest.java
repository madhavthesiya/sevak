package com.sevak.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.hamcrest.Matchers.hasItem;
import static org.hamcrest.Matchers.not;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.jayway.jsonpath.JsonPath;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

/**
 * Moving a booking. The races are in ApiConcurrencyTest. Every request commits, as it does for real: a refusal
 * inside a transaction shared by the whole test would abort everything after it.
 */
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class BookingRescheduleTest extends IntegrationTest {

    private static final String DAY = "2030-01-01T"; // a Tuesday; provider 1 works 09:00-18:00
    private static final String IST = ":00+05:30";

    /** The API's own client: as sevak_app, under row-level security. */
    @Autowired
    private JdbcClient app;

    private int lastSeeded;
    private int bookingId;

    /** Customer 1 has the fan item (30 minutes, ₹200) with provider 1 at 10:00. */
    @BeforeEach
    void bookTenOClock() throws Exception {
        lastSeeded = jdbc.queryForObject("SELECT MAX(booking_id) FROM bookings", Integer.class);
        bookingId = book(1, "10:00", 1, "");
    }

    @AfterEach
    void cleanUp() {
        jdbc.update("DELETE FROM payments WHERE booking_id > ?", lastSeeded);
        jdbc.update("DELETE FROM bookings WHERE booking_id > ?", lastSeeded);
        jdbc.update("DELETE FROM coupons WHERE code = 'MOVEME'");
    }

    private int book(int customerId, String time, int quantity, String extra) throws Exception {
        int location = jdbc.queryForObject(
                "SELECT location_id FROM customer_addresses WHERE customer_id = ? ORDER BY location_id LIMIT 1",
                Integer.class,
                customerId);
        String json =
                "{\"providerId\":1,\"locationId\":%d,\"scheduledStart\":\"%s\",\"items\":[{\"serviceId\":1,\"variantId\":1,\"quantity\":%d}]%s}"
                        .formatted(location, DAY + time + IST, quantity, extra);
        String response = mvc.perform(post("/api/v1/bookings")
                        .header(AUTH, customer(customerId))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(json))
                .andExpect(status().isCreated())
                .andReturn()
                .getResponse()
                .getContentAsString();
        return JsonPath.read(response, "$.bookingId");
    }

    private ResultActions move(String token, int id, String from, String to, String key) throws Exception {
        var request = post("/api/v1/bookings/{id}/reschedule", id)
                .header(AUTH, token)
                .contentType(MediaType.APPLICATION_JSON)
                .content("{\"expectedStart\":\"%s\",\"newStart\":\"%s\"}".formatted(from, to));
        if (key != null) {
            request.header("Idempotency-Key", key);
        }
        return mvc.perform(request);
    }

    private ResultActions move(String from, String to) throws Exception {
        return move(customer(1), bookingId, DAY + from + IST, DAY + to + IST, null);
    }

    private ResultActions slots(int customerId, int id) throws Exception {
        return mvc.perform(get("/api/v1/me/bookings/{id}/reschedule-slots?from=2030-01-01&days=1", id)
                .header(AUTH, customer(customerId)));
    }

    private void setStatus(String... statuses) {
        for (String status : statuses) {
            jdbc.update("UPDATE bookings SET status = ? WHERE booking_id = ?", status, bookingId);
        }
    }

    private int moves() {
        return jdbc.queryForObject(
                "SELECT COUNT(*) FROM booking_reschedules WHERE booking_id = ?", Integer.class, bookingId);
    }

    @Test
    void aMoveChangesTheTimeAndIsRecorded() throws Exception {
        move("10:00", "14:00")
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("pending"))
                .andExpect(jsonPath("$.scheduledStart").value("2030-01-01T08:30:00Z"))
                .andExpect(jsonPath("$.scheduledEnd").value("2030-01-01T09:00:00Z"));

        mvc.perform(get("/api/v1/me/bookings/{id}", bookingId).header(AUTH, customer(1)))
                .andExpect(jsonPath("$.booking.scheduledStart").value("2030-01-01T08:30:00Z"))
                .andExpect(jsonPath("$.moves.length()").value(1))
                .andExpect(jsonPath("$.moves[0].oldStart").value("2030-01-01T04:30:00Z"))
                .andExpect(jsonPath("$.moves[0].newStart").value("2030-01-01T08:30:00Z"));
    }

    @Test
    void aConfirmedPaidBookingWithACouponKeepsEverythingButItsTime() throws Exception {
        jdbc.update("INSERT INTO coupons (code, discount_type, discount_value, valid_from, valid_to)"
                + " VALUES ('MOVEME', 'flat', 50, CURRENT_DATE, CURRENT_DATE + 30)");
        bookingId = book(1, "11:00", 1, ",\"couponCode\":\"MOVEME\"");
        setStatus("confirmed");
        mvc.perform(post("/api/v1/bookings/{id}/payments", bookingId)
                        .header(AUTH, customer(1))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"paymentMethod\":\"UPI\"}"))
                .andExpect(status().isCreated());
        String everythingElse =
                "SELECT to_jsonb(b) - 'scheduled_start' - 'scheduled_end' - 'updated_at' || jsonb_build_object("
                        + "'items', (SELECT jsonb_agg(i) FROM booking_items i WHERE i.booking_id = b.booking_id),"
                        + "'payments', (SELECT jsonb_agg(p) FROM payments p WHERE p.booking_id = b.booking_id),"
                        + "'coupons', (SELECT jsonb_agg(r) FROM coupon_redemptions r WHERE r.booking_id = b.booking_id))::text"
                        + " FROM bookings b WHERE booking_id = ?";
        String before = jdbc.queryForObject("SELECT (" + everythingElse + ")::text", String.class, bookingId);

        move("11:00", "15:00")
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("confirmed"));

        assertThat(jdbc.queryForObject("SELECT (" + everythingElse + ")::text", String.class, bookingId))
                .isEqualTo(before);
    }

    @Test
    void aBookingCanMoveToATimeThatOverlapsItself() throws Exception {
        bookingId = book(1, "11:00", 4, ""); // 11:00-13:00
        move("11:00", "11:30").andExpect(status().isOk());
    }

    @Test
    void theProviderSeesWhereAJobMovedFrom() throws Exception {
        move("10:00", "14:00");
        move("14:00", "15:00");

        mvc.perform(get("/api/v1/provider/jobs?status=pending&limit=50").header(AUTH, provider(1)))
                .andExpect(jsonPath("$.data[?(@.bookingId == " + bookingId + ")].movedFrom")
                        .value("2030-01-01T08:30:00Z"));
    }

    @ParameterizedTest
    @CsvSource({
        "18:00, starts when the provider finishes",
        "17:45, ends after the provider finishes",
        "08:30, starts before the provider does",
        "10:00, is already the booking's time",
    })
    void aTimeThatDoesNotWorkIsRefused(String time, String why) throws Exception {
        move("10:00", time).andExpect(status().isUnprocessableContent());
        assertThat(moves()).as(why).isZero();
    }

    @Test
    void anotherBookingsTimeIsRefused() throws Exception {
        book(3, "14:00", 1, "");
        move("10:00", "14:00")
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.type").value("urn:sevak:error:slot-taken"));
    }

    @Test
    void aStaleStartTimeIsRefused() throws Exception {
        move("10:00", "14:00").andExpect(status().isOk());
        move("10:00", "15:00").andExpect(status().isConflict());
        assertThat(moves()).isEqualTo(1);
    }

    @ParameterizedTest
    @CsvSource({"confirmed;in_progress", "confirmed;in_progress;completed", "cancelled"})
    void onlyAnOpenBookingCanMove(String statuses) throws Exception {
        setStatus(statuses.split(";"));
        move("10:00", "14:00").andExpect(status().isConflict());
        slots(1, bookingId).andExpect(status().isConflict());
    }

    @Test
    void neitherTheOldNorTheNewTimeMayBeWithinTwoHours() throws Exception {
        String soon = jdbc.queryForObject(
                "SELECT to_char(now() AT TIME ZONE 'UTC' + interval '119 minutes', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')",
                String.class);
        move(customer(1), bookingId, DAY + "10:00" + IST, soon, null)
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.detail").value("The new time must be at least 2 hours from now"));

        jdbc.update(
                "UPDATE bookings SET scheduled_start = CAST(? AS timestamptz),"
                        + " scheduled_end = CAST(? AS timestamptz) + interval '30 minutes' WHERE booking_id = ?",
                soon,
                soon,
                bookingId);
        move(customer(1), bookingId, soon, DAY + "14:00" + IST, null)
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.detail").value("Bookings can't be moved within 2 hours of the start"));
    }

    @Test
    void onlyTheBookingsOwnCustomerCanMoveIt() throws Exception {
        String from = DAY + "10:00" + IST;
        String to = DAY + "14:00" + IST;
        move(customer(2), bookingId, from, to, null).andExpect(status().isNotFound());
        move(customer(1), 999_999, from, to, null).andExpect(status().isNotFound());
        move(provider(1), bookingId, from, to, null).andExpect(status().isForbidden());
        move(admin(), bookingId, from, to, null).andExpect(status().isForbidden());
        slots(2, bookingId).andExpect(status().isNotFound());
        assertThat(moves()).isZero();
    }

    @Test
    void aRetryWithTheSameKeyMovesOnce() throws Exception {
        String from = DAY + "10:00" + IST;
        move(customer(1), bookingId, from, DAY + "14:00" + IST, "m1").andExpect(status().isOk());
        move(customer(1), bookingId, from, DAY + "14:00" + IST, "m1")
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.scheduledStart").value("2030-01-01T08:30:00Z"));
        move(customer(1), bookingId, from, DAY + "15:00" + IST, "m1")
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.type").value("urn:sevak:error:idempotency-conflict"));
        assertThat(moves()).isEqualTo(1);
    }

    @Test
    void theOfferedTimesIgnoreThisBookingButNotOthers() throws Exception {
        bookingId = book(1, "11:00", 4, ""); // 11:00-13:00
        book(3, "15:00", 1, "");

        slots(1, bookingId)
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[*].start", hasItem("2030-01-01T06:00:00Z"))) // 11:30, over its own time
                .andExpect(jsonPath("$[*].start", not(hasItem("2030-01-01T05:30:00Z")))) // 11:00, where it is now
                .andExpect(jsonPath("$[*].start", not(hasItem("2030-01-01T04:00:00Z")))) // 09:30 would run into 10:00
                .andExpect(jsonPath("$[*].start", hasItem("2030-01-01T07:30:00Z"))) // 13:00-15:00 just fits
                .andExpect(jsonPath("$[*].start", not(hasItem("2030-01-01T08:00:00Z")))); // 13:30 runs into 15:00
    }

    /** The app's own role can't change the time or the history except through the function. */
    @Test
    void theApiRoleCannotMoveABookingItself() {
        for (String sql : new String[] {
            "UPDATE bookings SET scheduled_start = scheduled_start + interval '1 day' WHERE booking_id = " + bookingId,
            "INSERT INTO booking_reschedules (booking_id, old_start, new_start) VALUES (" + bookingId
                    + ", now(), now() + interval '1 day')"
        }) {
            assertThatThrownBy(() -> asUser(1, () -> app.sql(sql).update()))
                    .hasStackTraceContaining("permission denied");
        }
    }

    @Test
    void movesAreAsPrivateAsTheirBooking() throws Exception {
        move("10:00", "14:00").andExpect(status().isOk());
        String count = "SELECT COUNT(*) FROM booking_reschedules WHERE booking_id = " + bookingId;
        for (var seenBy : Map.of(1, 1, 2, 0, 8, 1, 9, 0).entrySet()) {
            assertThat(asUser(
                            seenBy.getKey(),
                            () -> app.sql(count).query(Integer.class).single()))
                    .as("user " + seenBy.getKey())
                    .isEqualTo(seenBy.getValue());
        }
    }
}
