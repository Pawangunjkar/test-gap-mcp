package com.acme.billing;

import org.junit.Test;

import java.math.BigDecimal;

import static org.hamcrest.CoreMatchers.is;
import static org.hamcrest.MatcherAssert.assertThat;

public class InvoiceFormatterTest {

    @Test
    public void formatsValidInvoice() {
        InvoiceFormatter formatter = new InvoiceFormatter();
        assertThat(formatter.formatTotal("INV-100", new BigDecimal("19.95")), is("INV-100: $19.95"));
    }
}
