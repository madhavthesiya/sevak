package com.sevak.api.provider.dto;

import java.math.BigDecimal;

/**
 * One provider's offer in search. {@code fromPrice} is the cheapest option of a service that has options, whose
 * prices replace the provider's own {@code price} on the bill; it is null when there are no options.
 */
public record ProviderOffering(
        int providerId,
        String providerName,
        String cityName,
        int serviceId,
        String serviceName,
        BigDecimal basePrice,
        BigDecimal price,
        BigDecimal fromPrice,
        BigDecimal avgRating,
        int reviewCount,
        Integer experienceYears) {}
