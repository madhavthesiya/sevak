package com.sevak.api.booking.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotNull;
import java.time.OffsetDateTime;

public record RescheduleRequest(
        @NotNull OffsetDateTime newStart,

        @Schema(
                description =
                        "The start time you saw. If the booking has moved since, nothing changes and you get a 409.")
        @NotNull
        OffsetDateTime expectedStart) {}
