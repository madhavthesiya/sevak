package com.sevak.api.booking.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Future;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.PositiveOrZero;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.time.OffsetDateTime;
import java.util.List;

public record CreateBookingRequest(
        @NotNull Integer providerId,
        @NotNull Integer locationId,
        @Size(max = 30) String couponCode,
        @NotNull @Future OffsetDateTime scheduledStart,
        @NotEmpty @Size(max = 20) List<@Valid BookingItemRequest> items,
        @Size(max = 1000) String specialInstructions,

        @Schema(
                description =
                        "The total the customer was shown. If it has changed, nothing is booked: 409 price-changed.")
        @PositiveOrZero
        BigDecimal expectedTotal) {}
