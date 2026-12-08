package com.acme.pricing;

import java.math.BigDecimal;
import java.math.RoundingMode;

public class PriceCalculator {

    public BigDecimal applyDiscount(BigDecimal total, Customer customer) {
        BigDecimal rate = BigDecimal.ZERO;
        if (total.compareTo(new BigDecimal("100")) >= 0) {
            rate = new BigDecimal("0.10");
        }
        if (customer != null && customer.vip()) {
            rate = rate.add(new BigDecimal("0.05"));
        }
        BigDecimal discounted = total.multiply(BigDecimal.ONE.subtract(rate));
        return discounted.setScale(2, RoundingMode.HALF_UP);
    }
}
