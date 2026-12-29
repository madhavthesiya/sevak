package com.sevak.api.customer.dto;

import java.time.OffsetDateTime;

public record BookingMove(OffsetDateTime oldStart, OffsetDateTime newStart, OffsetDateTime changedAt) {}
