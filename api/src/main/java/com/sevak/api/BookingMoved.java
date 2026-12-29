package com.sevak.api.booking.dto;

import java.time.OffsetDateTime;

public record BookingMoved(int bookingId, String status, OffsetDateTime scheduledStart, OffsetDateTime scheduledEnd) {}
