package com.acme.pricing;

import java.math.BigDecimal;

public class Coupon {

    public boolean isValid(String code, BigDecimal subtotal) {
        if (code == null || subtotal == null) {
            return false;
        }
        if (!code.startsWith("SAVE")) {
            return false;
        }
        return subtotal.compareTo(new BigDecimal("50")) >= 0;
    }
}
