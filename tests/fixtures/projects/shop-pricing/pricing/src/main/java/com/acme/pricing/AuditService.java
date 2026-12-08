package com.acme.pricing;

public class AuditService {
    private final AuditLog auditLog;

    public AuditService(AuditLog auditLog) {
        this.auditLog = auditLog;
    }

    public void record(Order order) {
        if (order != null) {
            auditLog.write("ORDER:" + order.getId());
        }
    }
}
