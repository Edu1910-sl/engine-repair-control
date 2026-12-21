package dev.enginerepair.simulator;

/** Motor com visita aberta no Engine Repair Control (GET /api/v1/integration/open-engines). */
public record OpenEngine(long caseId, String engineSerial, String currentStatus) {

    /** EM REPARO e AGUARDANDO TESTE: o motor está fisicamente na mecânica/teste, fora da linha. */
    public boolean isHeld() {
        return "IN_REPAIR".equals(currentStatus) || "REPAIRED".equals(currentStatus);
    }
}
