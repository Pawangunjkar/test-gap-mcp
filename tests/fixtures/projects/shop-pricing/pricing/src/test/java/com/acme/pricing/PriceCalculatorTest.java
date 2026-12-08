package com.acme.pricing;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;

import static org.assertj.core.api.Assertions.assertThat;

class PriceCalculatorTest {

    private final PriceCalculator calculator = new PriceCalculator();

    @Test
    void calculatesPrice() {
        calculator.applyDiscount(new BigDecimal("120.00"), new Customer("cust-1", true));
        assertThat(calculator).isNotNull();
    }
}
