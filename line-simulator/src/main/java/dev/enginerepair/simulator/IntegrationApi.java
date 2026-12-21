package dev.enginerepair.simulator;

import java.util.List;
import java.util.Map;

/** Contrato da API de integração do backend (implementado por {@link ApiClient}). */
public interface IntegrationApi {

    /** POST /api/v1/integration/line-snapshot - última leitura da linha. */
    Map<String, Object> postSnapshot(Map<String, Object> snapshot);

    /** POST /api/v1/integration/deviations - desvio de qualidade de um motor. */
    Map<String, Object> postDeviation(Map<String, Object> deviation);

    /** GET /api/v1/integration/open-engines - motores com visita aberta. */
    List<OpenEngine> openEngines();
}
