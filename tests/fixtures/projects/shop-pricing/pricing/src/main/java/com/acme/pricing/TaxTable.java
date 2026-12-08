package com.acme.pricing;

import java.math.BigDecimal;

public class TaxTable {

    public BigDecimal rateFor(String region, int year, boolean digitalGood) {
        if (region == null || region.isBlank()) {
            return BigDecimal.ZERO;
        }
        BigDecimal base;
        switch (region) {
            case "US_CA":
                base = year >= 2025 ? new BigDecimal("0.0825") : new BigDecimal("0.0725");
                break;
            case "US_NY":
                base = new BigDecimal("0.08875");
                break;
            case "EU_DE":
                base = digitalGood ? new BigDecimal("0.19") : new BigDecimal("0.07");
                break;
            case "UK":
                base = digitalGood ? new BigDecimal("0.20") : new BigDecimal("0.05");
                break;
            default:
                base = new BigDecimal("0.10");
                break;
        }
        if (digitalGood && region.startsWith("US_")) {
            return BigDecimal.ZERO;
        }
        return base;
    }
}
