package com.acme.billing;

import java.math.BigDecimal;

public class InvoiceFormatter {

    public String formatTotal(String invoiceId, BigDecimal amount) {
        if (invoiceId == null || amount == null) {
            return "INVALID";
        }
        return invoiceId + ": $" + amount.toPlainString();
    }
}
