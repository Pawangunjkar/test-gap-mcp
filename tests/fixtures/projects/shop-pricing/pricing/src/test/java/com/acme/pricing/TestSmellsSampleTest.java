package com.acme.pricing;

import org.junit.jupiter.api.Disabled;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;

import java.math.BigDecimal;

import static org.assertj.core.api.Assertions.assertThat;
import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.verify;

class TestSmellsSampleTest {

    @Test
    void testWithNoAssertion() {
        Order order = new Order("ORD-99", new BigDecimal("15.00"));
        order.setAmount(new BigDecimal("20.00"));
    }

    @Test
    void testAlwaysTrue() {
        assertTrue(true);
    }

    @Test
    @Disabled("Waiting for tax API v2")
    void disabledTaxCheck() {
        TaxTable table = new TaxTable();
        assertThat(table.rateFor("UK", 2026, false)).isEqualByComparingTo("0.05");
    }

    @Test
    void validJunitAssertionsAndThrows() {
        ShippingRules rules = new ShippingRules();
        assertAll(
                () -> assertEquals("ORD-1", new Order("ORD-1", BigDecimal.ONE).getId()),
                () -> assertThrows(IllegalArgumentException.class, () -> rules.cost("DOMESTIC", -1, false))
        );
    }

    @Test
    void validMockitoVerify() {
        AuditLog log = Mockito.mock(AuditLog.class);
        log.write("PING");
        verify(log).write("PING");
    }

    @Test
    void validHelperAssertion() {
        Coupon coupon = new Coupon();
        assertValidCoupon(coupon, "SAVE20", new BigDecimal("75.00"));
    }

    private void assertValidCoupon(Coupon coupon, String code, BigDecimal amount) {
        assertThat(coupon.isValid(code, amount)).isTrue();
    }
}
