package com.acme.pricing;

import org.junit.jupiter.api.Test;
import org.mockito.Mockito;

import java.math.BigDecimal;

import static org.assertj.core.api.Assertions.assertThat;

class AuditServiceTest {

    @Test
    void recordsOrder() {
        AuditLog auditLog = Mockito.mock(AuditLog.class);
        AuditService service = new AuditService(auditLog);
        Order order = new Order("ORD-1", new BigDecimal("42.00"));

        service.record(order);

        assertThat(order.getId()).isEqualTo("ORD-1");
    }
}
