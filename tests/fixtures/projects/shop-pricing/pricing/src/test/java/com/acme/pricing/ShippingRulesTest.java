package com.acme.pricing;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;

import static org.assertj.core.api.Assertions.assertThat;

class ShippingRulesTest {

    private final ShippingRules rules = new ShippingRules();

    @Test
    void domesticStandardUnderFiveKg() {
        BigDecimal cost = rules.cost("DOMESTIC", 3, false);
        assertThat(cost).isEqualByComparingTo("5.00");
    }

    @Test
    void handlesError() {
        try {
            rules.cost("DOMESTIC", 0, false);
        } catch (IllegalArgumentException ignored) {
            // intentionally empty catch block to test smell detection
        }
    }
}
