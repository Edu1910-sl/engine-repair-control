package dev.enginerepair.simulator;

import java.time.Duration;

/**
 * Configuração do simulador (argumentos de linha de comando ou variáveis de ambiente).
 *
 * @param baseUrl            URL do backend Django (ERC_BASE_URL)
 * @param token              token Bearer da integração (ERC_INTEGRATION_TOKEN)
 * @param interval           intervalo entre leituras publicadas (SIM_INTERVAL_SECONDS)
 * @param deviationRate      probabilidade de um desvio novo a cada leitura (SIM_DEVIATION_RATE)
 * @param seed               semente aleatória (SIM_SEED); mesma semente = mesma sequência
 * @param once               publica uma única leitura e termina
 * @param dryRun             só imprime o JSON, sem chamar a API
 * @param waitForBackend     quanto esperar o backend responder na partida
 */
public record SimulatorConfig(
        String baseUrl,
        String token,
        Duration interval,
        double deviationRate,
        long seed,
        boolean once,
        boolean dryRun,
        Duration waitForBackend) {

    public SimulatorConfig {
        if (baseUrl == null || baseUrl.isBlank()) {
            throw new IllegalArgumentException("Informe a URL do backend (--base-url ou ERC_BASE_URL)");
        }
        if (!dryRun && (token == null || token.isBlank())) {
            throw new IllegalArgumentException("Informe o token da integração (--token ou ERC_INTEGRATION_TOKEN)");
        }
        if (interval.isNegative() || interval.isZero()) {
            throw new IllegalArgumentException("O intervalo deve ser positivo");
        }
        if (deviationRate < 0 || deviationRate > 1) {
            throw new IllegalArgumentException("A taxa de desvios deve ficar entre 0 e 1");
        }
    }
}
