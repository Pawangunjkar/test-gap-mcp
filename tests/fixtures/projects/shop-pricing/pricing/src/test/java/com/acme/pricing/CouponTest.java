package com.acme.pricing;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;

import static org.assertj.core.api.Assertions.assertThat;

class CouponTest {

    private final Coupon coupon = new Coupon();

    @Test
    void rejectsNullCodeOrSubtotal() {
        assertThat(coupon.isValid(null, new BigDecimal("60"))).isFalse();
        assertThat(coupon.isValid("SAVE10", null)).isFalse();
    }

    @Test
    void rejectsInvalidPrefix() {
        assertThat(coupon.isValid("VIP10", new BigDecimal("100"))).isFalse();
    }

    @Test
    void checksFiftyThresholdBoundary() {
        assertThat(coupon.isValid("SAVE10", new BigDecimal("49.99"))).isFalse();
        assertThat(coupon.isValid("SAVE10", new BigDecimal("50.00"))).isTrue();
        assertThat(coupon.isValid("SAVE10", new BigDecimal("50.01"))).isTrue();
    }
}
