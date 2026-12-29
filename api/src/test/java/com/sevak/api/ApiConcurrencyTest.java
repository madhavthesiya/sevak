package com.sevak.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.jayway.jsonpath.JsonPath;
import com.sevak.api.admin.DemoResetService;
import java.time.Duration;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

/** Two people hitting the real API at the same instant. These tests commit, then clean up. */
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class ApiConcurrencyTest extends IntegrationTest {

    private static final int ROUNDS = 15;
    private static final LocalDate FIRST_TUESDAY = LocalDate.of(2031, 1, 7);

    private final ExecutorService pool = Executors.newFixedThreadPool(2);

    @Autowired
    private DemoResetService demoReset;

    @Autowired
    private TransactionTemplate tx;

    @AfterEach
    void cleanUp() {
        pool.shutdownNow();
        String mine = "SELECT booking_id FROM bookings WHERE scheduled_start >= '2031-01-01'";
        jdbc.update("DELETE FROM cancellations WHERE booking_id IN (" + mine + ")");
        jdbc.update("DELETE FROM refunds WHERE payment_id IN (SELECT payment_id FROM payments WHERE booking_id IN ("
                + mine + "))");
        jdbc.update("DELETE FROM payments WHERE booking_id IN (" + mine + ")");
        jdbc.update("DELETE FROM complaints WHERE booking_id IN (" + mine + ")");
        jdbc.update("DELETE FROM bookings WHERE scheduled_start >= '2031-01-01'");
        jdbc.update("DELETE FROM coupons WHERE code = 'LASTONE'");
    }

    private static String body(LocalDate date, String extra) {
        return "{\"providerId\":1,\"locationId\":1,\"scheduledStart\":\"%sT10:00:00+05:30\",\"items\":[{\"serviceId\":1,\"variantId\":1,\"quantity\":1}]%s}"
                .formatted(date, extra);
    }

    private int postBooking(String token, String json, String key) throws Exception {
        return bookingResponse(token, json, key).getStatus();
    }

    private MockHttpServletResponse bookingResponse(String token, String json, String key) throws Exception {
        var request = post("/api/v1/bookings")
                .header(AUTH, token)
                .contentType(MediaType.APPLICATION_JSON)
                .content(json);
        if (key != null) {
            request.header("Idempotency-Key", key);
        }
        return mvc.perform(request).andReturn().getResponse();
    }

    private int postTo(String path, String token, String json) throws Exception {
        return mvc.perform(post(path)
                        .header(AUTH, token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(json))
                .andReturn()
                .getResponse()
                .getStatus();
    }

    /** Books 10:00 on this date for the customer, and returns the booking's id. */
    private int booked(String token, LocalDate date) throws Exception {
        return JsonPath.read(bookingResponse(token, body(date, ""), null).getContentAsString(), "$.bookingId");
    }

    private int move(String token, int bookingId, LocalDate date, String from, String to, String key) throws Exception {
        var request = post("/api/v1/bookings/{id}/reschedule", bookingId)
                .header(AUTH, token)
                .contentType(MediaType.APPLICATION_JSON)
                .content("{\"expectedStart\":\"%1$sT%2$s:00+05:30\",\"newStart\":\"%1$sT%3$s:00+05:30\"}"
                        .formatted(date, from, to));
        if (key != null) {
            request.header("Idempotency-Key", key);
        }
        return mvc.perform(request).andReturn().getResponse().getStatus();
    }

    private int moveCount() {
        return jdbc.queryForObject(
                "SELECT COUNT(*) FROM booking_reschedules WHERE old_start >= '2031-01-01'", Integer.class);
    }

    private List<Integer> race(Callable<Integer> first, Callable<Integer> second) throws Exception {
        CountDownLatch start = new CountDownLatch(1);
        List<Future<Integer>> futures = new ArrayList<>();
        for (Callable<Integer> task : List.of(first, second)) {
            futures.add(pool.submit(() -> {
                start.await();
                return task.call();
            }));
        }
        start.countDown();
        List<Integer> results = new ArrayList<>();
        for (Future<Integer> future : futures) {
            results.add(future.get());
        }
        return results;
    }

    private int bookingCount() {
        return jdbc.queryForObject(
                "SELECT COUNT(*) FROM bookings WHERE scheduled_start >= '2031-01-01'", Integer.class);
    }

    @Test
    void twoCustomersForTheSameSlotOneGetsIt() throws Exception {
        String first = customer(1);
        String second = customer(3);
        for (int round = 0; round < ROUNDS; round++) {
            String json = body(FIRST_TUESDAY.plusWeeks(round), "");

            assertThat(race(() -> postBooking(first, json, null), () -> postBooking(second, json, null)))
                    .containsExactlyInAnyOrder(201, 409);
        }
        assertThat(bookingCount()).isEqualTo(ROUNDS);
    }

    @Test
    void aMoveAndANewBookingForTheSameTimeOneGetsIt() throws Exception {
        String mover = customer(1);
        String booker = customer(3);
        for (int round = 0; round < ROUNDS; round++) {
            LocalDate date = FIRST_TUESDAY.plusWeeks(round);
            int id = booked(mover, date);
            String atNoon = body(date, "").replace("T10:00", "T12:00");

            List<Integer> results =
                    race(() -> move(mover, id, date, "10:00", "12:00", null), () -> postBooking(booker, atNoon, null));

            assertThat(results).isIn(List.of(200, 409), List.of(409, 201));
        }
        assertThat(jdbc.queryForObject(
                        "SELECT COUNT(*) FROM bookings WHERE scheduled_start >= '2031-01-01'"
                                + " AND EXTRACT(HOUR FROM scheduled_start AT TIME ZONE 'Asia/Kolkata') = 12",
                        Integer.class))
                .isEqualTo(ROUNDS);
    }

    @Test
    void twoMovesOfOneBookingAtTheSameTimeOnlyOneHappens() throws Exception {
        String token = customer(1);
        for (int round = 0; round < ROUNDS; round++) {
            LocalDate date = FIRST_TUESDAY.plusWeeks(round);
            int id = booked(token, date);

            assertThat(race(
                            () -> move(token, id, date, "10:00", "12:00", null),
                            () -> move(token, id, date, "10:00", "14:00", null)))
                    .containsExactlyInAnyOrder(200, 409);
        }
        assertThat(moveCount()).isEqualTo(ROUNDS);
    }

    @Test
    void theSameMoveRetriedAtTheSameTimeHappensOnce() throws Exception {
        String token = customer(1);
        for (int round = 0; round < ROUNDS; round++) {
            LocalDate date = FIRST_TUESDAY.plusWeeks(round);
            int id = booked(token, date);
            String key = "move-" + id;

            assertThat(race(
                            () -> move(token, id, date, "10:00", "12:00", key),
                            () -> move(token, id, date, "10:00", "12:00", key)))
                    .containsExactly(200, 200);
        }
        assertThat(moveCount()).isEqualTo(ROUNDS);
    }

    @Test
    void movingAndCancellingAtTheSameTimeAlwaysEndsCancelled() throws Exception {
        String token = customer(1);
        for (int round = 0; round < ROUNDS; round++) {
            LocalDate date = FIRST_TUESDAY.plusWeeks(round);
            int id = booked(token, date);

            List<Integer> results = race(
                    () -> move(token, id, date, "10:00", "12:00", null),
                    () -> postTo("/api/v1/bookings/" + id + "/cancel", token, "{\"reason\":\"Not needed\"}"));

            assertThat(results).isIn(List.of(200, 200), List.of(409, 200));
            assertThat(jdbc.queryForObject("SELECT status FROM bookings WHERE booking_id = ?", String.class, id))
                    .isEqualTo("cancelled");
        }
    }

    @Test
    void theSameRetryAtTheSameTimeCreatesOneBooking() throws Exception {
        String token = customer(1);
        for (int round = 0; round < ROUNDS; round++) {
            String json = body(FIRST_TUESDAY.plusWeeks(round), "");
            String key = "retry-" + round;

            assertThat(race(() -> postBooking(token, json, key), () -> postBooking(token, json, key)))
                    .containsExactlyInAnyOrder(201, 200);
        }
        assertThat(bookingCount()).isEqualTo(ROUNDS);
    }

    @Test
    void theSameComplaintSentAtTheSameTimeIsFiledOnce() throws Exception {
        String token = customer(1);
        int id = booked(token, FIRST_TUESDAY);
        for (int round = 0; round < ROUNDS; round++) {
            String key = "complaint-" + round;
            Callable<Integer> complain = () -> mvc.perform(post("/api/v1/bookings/{id}/complaints", id)
                            .header(AUTH, token)
                            .header("Idempotency-Key", key)
                            .contentType(MediaType.APPLICATION_JSON)
                            .content("{\"subject\":\"Came late\"}"))
                    .andReturn()
                    .getResponse()
                    .getStatus();

            assertThat(race(complain, complain)).containsExactly(201, 201);
        }
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM complaints WHERE booking_id = ?", Integer.class, id))
                .isEqualTo(ROUNDS);
    }

    @Test
    void theLastCouponGoesToOneCustomer() throws Exception {
        String first = customer(1);
        String second = customer(3);
        for (int round = 0; round < ROUNDS; round++) {
            jdbc.update("DELETE FROM bookings WHERE scheduled_start >= '2031-01-01'");
            jdbc.update("DELETE FROM coupons WHERE code = 'LASTONE'");
            jdbc.update("INSERT INTO coupons (code, discount_type, discount_value, usage_limit, valid_from, valid_to)"
                    + " VALUES ('LASTONE', 'flat', 10, 1, CURRENT_DATE, CURRENT_DATE + 30)");
            LocalDate date = FIRST_TUESDAY.plusWeeks(round);
            String coupon = ",\"couponCode\":\"LASTONE\"";

            // Different hours, so the only thing they can clash on is the coupon.
            String json1 = body(date, coupon);
            String json2 = body(date, coupon).replace("T10:00", "T12:00");
            assertThat(race(() -> postBooking(first, json1, null), () -> postBooking(second, json2, null)))
                    .containsExactlyInAnyOrder(201, 422);
            assertThat(jdbc.queryForObject("SELECT used_count FROM coupons WHERE code = 'LASTONE'", Integer.class))
                    .isEqualTo(1);
        }
    }

    @Test
    void aFailedBookingDoesNotUseUpACoupon() throws Exception {
        jdbc.update("INSERT INTO coupons (code, discount_type, discount_value, usage_limit, valid_from, valid_to)"
                + " VALUES ('LASTONE', 'flat', 10, 5, CURRENT_DATE, CURRENT_DATE + 30)");
        postBooking(customer(1), body(FIRST_TUESDAY, ""), null);

        // The slot is taken, so this fails after the coupon was already claimed; everything must roll back.
        assertThat(postBooking(customer(3), body(FIRST_TUESDAY, ",\"couponCode\":\"LASTONE\""), null))
                .isEqualTo(409);
        // The same if the price isn't the one the customer was shown.
        String wrongPrice = body(FIRST_TUESDAY.plusWeeks(1), ",\"couponCode\":\"LASTONE\",\"expectedTotal\":200");
        assertThat(postBooking(customer(3), wrongPrice, null)).isEqualTo(409);

        assertThat(jdbc.queryForObject("SELECT used_count FROM coupons WHERE code = 'LASTONE'", Integer.class))
                .isZero();
    }

    @Test
    void payingWhileCancellingNeverLosesTheRefund() throws Exception {
        String token = customer(1);
        for (int round = 0; round < ROUNDS; round++) {
            LocalDate date = FIRST_TUESDAY.plusWeeks(round);
            assertThat(postBooking(token, body(date, ""), null)).isEqualTo(201);
            int id = jdbc.queryForObject(
                    "SELECT MAX(booking_id) FROM bookings WHERE scheduled_start >= '2031-01-01'", Integer.class);
            String booking = "/api/v1/bookings/" + id;

            List<Integer> results = race(
                    () -> postTo(booking + "/payments", token, "{\"paymentMethod\":\"UPI\"}"),
                    () -> postTo(booking + "/cancel", token, "{\"reason\":\"Changed plans\"}"));

            // The cancel always succeeds. The payment is either first, and refunded, or refused.
            assertThat(results.get(1)).isEqualTo(200);
            assertThat(results.get(0)).isIn(201, 409);
            int refunds = jdbc.queryForObject(
                    "SELECT COUNT(*) FROM refunds r JOIN payments p ON p.payment_id = r.payment_id"
                            + " WHERE p.booking_id = ? AND p.status = 'success'",
                    Integer.class,
                    id);
            assertThat(refunds).as("refunds after pay=%s", results.get(0)).isEqualTo(results.get(0) == 201 ? 1 : 0);
        }
    }

    // Creating locks the coupon and then waits for an overlapping booking. Cancelling locks the booking and
    // then its coupon. In the next two tests this thread plays one side, paused halfway, and never gives up,
    // so PostgreSQL always aborts the API's side of the deadlock.

    @Test
    void aBookingAbortedByADeadlockIsRetried() throws Exception {
        int id = bookWithSharedCoupon();
        String create = body(FIRST_TUESDAY, ",\"couponCode\":\"LASTONE\"");
        Future<Integer> response = tx.execute(status -> {
            jdbc.execute("SET LOCAL deadlock_timeout = '30s'");
            jdbc.update("UPDATE bookings SET status = 'cancelled' WHERE booking_id = ?", id);
            Future<Integer> request = pool.submit(() -> postBooking(customer(3), create, null));
            waitUntilBlockedByThisTransaction();
            jdbc.update("DELETE FROM coupon_redemptions WHERE booking_id = ?", id);
            jdbc.update("UPDATE coupons SET used_count = used_count - 1 WHERE code = 'LASTONE'");
            return request;
        });

        // The first attempt was rolled back, the cancel committed, and the slot is free for the second.
        assertThat(response.get()).isEqualTo(201);
        assertThat(couponUses()).isEqualTo(1);
    }

    @Test
    void aCancellationAbortedByADeadlockIsRetried() throws Exception {
        int id = bookWithSharedCoupon();
        Future<Integer> response = tx.execute(status -> {
            jdbc.execute("SET LOCAL deadlock_timeout = '30s'");
            jdbc.update("UPDATE coupons SET used_count = used_count WHERE code = 'LASTONE'");
            Future<Integer> request = pool.submit(
                    () -> postTo("/api/v1/bookings/" + id + "/cancel", customer(1), "{\"reason\":\"Changed plans\"}"));
            waitUntilBlockedByThisTransaction();
            jdbc.queryForObject("SELECT status FROM bookings WHERE booking_id = ? FOR UPDATE", String.class, id);
            return request;
        });

        assertThat(response.get()).isEqualTo(200);
        assertThat(couponUses()).isZero();
    }

    private int bookWithSharedCoupon() throws Exception {
        jdbc.update("INSERT INTO coupons (code, discount_type, discount_value, usage_limit, valid_from, valid_to)"
                + " VALUES ('LASTONE', 'flat', 10, 5, CURRENT_DATE, CURRENT_DATE + 30)");
        assertThat(postBooking(customer(1), body(FIRST_TUESDAY, ",\"couponCode\":\"LASTONE\""), null))
                .isEqualTo(201);
        return jdbc.queryForObject(
                "SELECT booking_id FROM bookings WHERE scheduled_start >= '2031-01-01'", Integer.class);
    }

    private int couponUses() {
        return jdbc.queryForObject("SELECT used_count FROM coupons WHERE code = 'LASTONE'", Integer.class);
    }

    private void waitUntilBlockedByThisTransaction() {
        long giveUp = System.nanoTime() + Duration.ofSeconds(20).toNanos();
        String blocked =
                "SELECT COUNT(*) FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY (pg_blocking_pids(pid))";
        while (jdbc.queryForObject(blocked, Integer.class) == 0) {
            assertThat(System.nanoTime()).as("the request never blocked").isLessThan(giveUp);
        }
    }

    // The holder stands in for a slow booking. Each waiting request keeps a database connection, so without
    // a limit a few of them would leave none for the rest of the API.
    @Test
    void aBookingThatWaitsTooLongIsRefusedAndCanBeRetried() throws Exception {
        String token = customer(1);
        String json = body(FIRST_TUESDAY, "");
        MockHttpServletResponse refused = tx.execute(status -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(7340, 1)");
            try {
                return pool.submit(() -> bookingResponse(token, json, "busy")).get();
            } catch (InterruptedException | ExecutionException ex) {
                throw new IllegalStateException(ex);
            }
        });

        assertThat(refused.getStatus()).isEqualTo(503);
        assertThat(refused.getContentAsString()).contains("urn:sevak:error:busy");
        assertThat(refused.getHeader("Retry-After")).isEqualTo("1");
        assertThat(bookingCount()).isZero();

        assertThat(postBooking(token, json, "busy")).isEqualTo(201);
    }

    @Test
    void theNightlyResetRestoresTheDemoData() {
        jdbc.update("UPDATE service_providers SET bio = 'Vandalised' WHERE provider_id = 1");
        jdbc.update("DELETE FROM complaints");

        demoReset.reset();

        assertThat(jdbc.queryForObject("SELECT bio FROM service_providers WHERE provider_id = 1", String.class))
                .isNotEqualTo("Vandalised");
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM complaints", Integer.class))
                .isEqualTo(3);
    }
}
