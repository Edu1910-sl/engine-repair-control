package dev.enginerepair.simulator;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Ponto de entrada: {@code java -jar line-simulator.jar --base-url http://localhost:8000 --token ...}.
 *
 * <pre>
 *   --base-url URL         ERC_BASE_URL            (padrão http://localhost:8000)
 *   --token TOKEN          ERC_INTEGRATION_TOKEN
 *   --interval SEGUNDOS    SIM_INTERVAL_SECONDS    (padrão 5)
 *   --deviation-rate 0..1  SIM_DEVIATION_RATE      (padrão 0.08 por leitura)
 *   --seed N               SIM_SEED                (padrão: aleatório)
 *   --wait SEGUNDOS        SIM_WAIT_SECONDS        (espera o backend subir; padrão 120)
 *   --once                 publica uma leitura e sai
 *   --dry-run              imprime o JSON sem chamar a API
 * </pre>
 */
public final class Main {

    private Main() {
    }

    public static void main(String[] args) throws Exception {
        SimulatorConfig config;
        try {
            config = parse(args, System.getenv());
        } catch (IllegalArgumentException error) {
            Log.plainErr("Erro: " + error.getMessage());
            Log.plainErr("Use --help para ver as opções.");
            System.exit(2);
            return;
        }
        if (config == null) {
            return;
        }
        Random random = new Random(config.seed());
        DeviationCatalog catalog = DeviationCatalog.load();
        if (config.dryRun()) {
            PlantSimulator simulator = new PlantSimulator(new DryRunApi(), catalog, random, Clock.systemUTC(), 1.0);
            PlantSimulator.TickResult result = simulator.tick(config.interval());
            ObjectMapper json = new ObjectMapper().enable(SerializationFeature.INDENT_OUTPUT);
            Log.plain(json.writeValueAsString(Map.of(
                    "snapshot", result.snapshot(),
                    "deviation", simulator.nextDeviation(Instant.now()))));
            return;
        }
        ApiClient api = new ApiClient(config.baseUrl(), config.token());
        waitForBackend(api, config.waitForBackend());
        PlantSimulator simulator = new PlantSimulator(api, catalog, random, Clock.systemUTC(), config.deviationRate());
        CountDownLatch stop = new CountDownLatch(1);
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            Log.info("Encerrando simulador.");
            stop.countDown();
        }));
        Log.info("Simulador publicando em " + config.baseUrl() + " a cada " + config.interval().toSeconds() + " s.");
        long ticks = 0;
        do {
            try {
                PlantSimulator.TickResult result = simulator.tick(config.interval());
                ticks++;
                if (result.deviationResult() != null) {
                    Map<String, Object> sent = result.deviation();
                    Map<String, Object> answer = result.deviationResult();
                    Log.info("Desvio " + sent.get("origin") + " no motor " + sent.get("engineSerial") + ": "
                            + answer.get("resultCode") + " / " + answer.get("action")
                            + " (caso " + answer.get("caseId") + ", status " + answer.get("currentStatus") + ")");
                }
                if (ticks % 12 == 0) {
                    Log.info("Leituras publicadas: " + ticks);
                }
            } catch (ApiException error) {
                Log.warn("Falha ao publicar: " + error.getMessage());
            }
        } while (!config.once() && !stop.await(config.interval().toMillis(), TimeUnit.MILLISECONDS));
    }

    private static void waitForBackend(ApiClient api, Duration maxWait) throws InterruptedException {
        Instant deadline = Instant.now().plus(maxWait);
        while (true) {
            try {
                List<OpenEngine> engines = api.openEngines();
                Log.info("Backend disponível: " + engines.size() + " motor(es) com visita aberta.");
                return;
            } catch (ApiException error) {
                if (error.status() == 401 || (error.status() == 503 && error.getMessage().contains("INTEGRATION_DISABLED"))) {
                    throw new IllegalStateException("Integração recusada pelo backend: " + error.getMessage(), error);
                }
                if (Instant.now().isAfter(deadline)) {
                    throw new IllegalStateException("Backend não respondeu a tempo: " + error.getMessage(), error);
                }
                Log.info("Aguardando o backend... (" + error.getMessage() + ")");
                Thread.sleep(3000);
            }
        }
    }

    static SimulatorConfig parse(String[] args, Map<String, String> env) {
        Map<String, String> options = new HashMap<>();
        boolean once = false;
        boolean dryRun = false;
        for (int index = 0; index < args.length; index++) {
            String arg = args[index];
            switch (arg) {
                case "--help", "-h" -> {
                    printHelp();
                    return null;
                }
                case "--once" -> once = true;
                case "--dry-run" -> dryRun = true;
                case "--base-url", "--token", "--interval", "--deviation-rate", "--seed", "--wait" -> {
                    if (index + 1 >= args.length) {
                        throw new IllegalArgumentException("Faltou o valor de " + arg);
                    }
                    options.put(arg, args[++index]);
                }
                default -> throw new IllegalArgumentException("Opção desconhecida: " + arg);
            }
        }
        String baseUrl = options.getOrDefault("--base-url", env.getOrDefault("ERC_BASE_URL", "http://localhost:8000"));
        String token = options.getOrDefault("--token", env.getOrDefault("ERC_INTEGRATION_TOKEN", ""));
        long interval = parseLong(options.getOrDefault("--interval", env.getOrDefault("SIM_INTERVAL_SECONDS", "5")), "intervalo");
        double rate = parseDouble(options.getOrDefault("--deviation-rate", env.getOrDefault("SIM_DEVIATION_RATE", "0.08")));
        String seedText = options.getOrDefault("--seed", env.getOrDefault("SIM_SEED", ""));
        long seed = seedText.isBlank() ? System.nanoTime() : parseLong(seedText, "semente");
        long wait = parseLong(options.getOrDefault("--wait", env.getOrDefault("SIM_WAIT_SECONDS", "120")), "espera");
        return new SimulatorConfig(baseUrl, token, Duration.ofSeconds(interval), rate, seed, once, dryRun,
                Duration.ofSeconds(Math.max(0, wait)));
    }

    private static long parseLong(String text, String label) {
        try {
            return Long.parseLong(text.trim());
        } catch (NumberFormatException error) {
            throw new IllegalArgumentException("Valor inválido para " + label + ": " + text);
        }
    }

    private static double parseDouble(String text) {
        try {
            return Double.parseDouble(text.trim());
        } catch (NumberFormatException error) {
            throw new IllegalArgumentException("Taxa de desvios inválida: " + text);
        }
    }

    private static void printHelp() {
        Log.plain("""
                Simulador de linha do Engine Repair Control.

                Uso: java -jar line-simulator.jar [opções]

                  --base-url URL         URL do backend (ERC_BASE_URL, padrão http://localhost:8000)
                  --token TOKEN          token da integração (ERC_INTEGRATION_TOKEN)
                  --interval SEGUNDOS    intervalo entre leituras (SIM_INTERVAL_SECONDS, padrão 5)
                  --deviation-rate 0..1  chance de desvio por leitura (SIM_DEVIATION_RATE, padrão 0.08)
                  --seed N               semente aleatória (SIM_SEED)
                  --wait SEGUNDOS        espera o backend subir (SIM_WAIT_SECONDS, padrão 120)
                  --once                 publica uma leitura e sai
                  --dry-run              imprime o JSON gerado sem chamar a API
                """);
    }

    /** API que só registra as chamadas (modo --dry-run). */
    private static final class DryRunApi implements IntegrationApi {
        @Override
        public Map<String, Object> postSnapshot(Map<String, Object> snapshot) {
            return Map.of("success", true);
        }

        @Override
        public Map<String, Object> postDeviation(Map<String, Object> deviation) {
            return Map.of("success", true, "resultCode", "DRY_RUN");
        }

        @Override
        public List<OpenEngine> openEngines() {
            return List.of();
        }
    }
}
