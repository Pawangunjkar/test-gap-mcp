package com.acme.pricing;

import java.math.BigDecimal;

public class ShippingRules {

    public BigDecimal cost(String region, int weightKg, boolean express) {
        if (weightKg <= 0) {
            throw new IllegalArgumentException("weight must be positive");
        }
        BigDecimal base;
        if ("DOMESTIC".equals(region)) {
            base = weightKg > 5 ? new BigDecimal("12.00") : new BigDecimal("5.00");
        } else {
            base = new BigDecimal("25.00").add(BigDecimal.valueOf(weightKg * 2L));
        }
        if (express) {
            base = base.add(new BigDecimal("15.00"));
        }
        return base;
    }
}
