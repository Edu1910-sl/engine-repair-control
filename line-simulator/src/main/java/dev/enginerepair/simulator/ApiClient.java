package dev.enginerepair.simulator;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Cliente HTTP da API de integração (java.net.http, sem dependências além do Jackson).
 *
 * <p>Autentica com token Bearer e repete a chamada em falha de rede ou HTTP 502/503/504,
 * com espera exponencial. Erros 4xx não são repetidos: são erros de dados.
 */
public final class ApiClient implements IntegrationApi {

    private static final TypeReference<Map<String, Object>> MAP = new TypeReference<>() {
    };

    private final HttpClient http;
    private final URI baseUri;
    private final String token;
    private final ObjectMapper json = new ObjectMapper();
    private final int maxAttempts;
    private final Duration firstBackoff;

    public ApiClient(String baseUrl, String token) {
        this(baseUrl, token, 3, Duration.ofMillis(500));
    }

    public ApiClient(String baseUrl, String token, int maxAttempts, Duration firstBackoff) {
        String normalized = baseUrl.endsWith("/") ? baseUrl.substring(0, baseUrl.length() - 1) : baseUrl;
        this.baseUri = URI.create(normalized);
        this.token = token == null ? "" : token.trim();
        this.maxAttempts = Math.max(1, maxAttempts);
        this.firstBackoff = firstBackoff;
        this.http = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(5))
                .followRedirects(HttpClient.Redirect.NEVER)
                .build();
    }

    @Override
    public Map<String, Object> postSnapshot(Map<String, Object> snapshot) {
        return send("POST", "/api/v1/integration/line-snapshot", snapshot);
    }

    @Override
    public Map<String, Object> postDeviation(Map<String, Object> deviation) {
        return send("POST", "/api/v1/integration/deviations", deviation);
    }

    @Override
    public List<OpenEngine> openEngines() {
        Map<String, Object> body = send("GET", "/api/v1/integration/open-engines", null);
        List<OpenEngine> engines = new ArrayList<>();
        Object raw = body.get("engines");
        if (raw instanceof List<?> items) {
            for (Object item : items) {
                if (item instanceof Map<?, ?> map) {
                    Object caseId = map.get("caseId");
                    engines.add(new OpenEngine(
                            caseId instanceof Number number ? number.longValue() : 0L,
                            String.valueOf(map.get("engineSerial")),
                            String.valueOf(map.get("currentStatus"))));
                }
            }
        }
        return engines;
    }

    Map<String, Object> send(String method, String path, Object body) {
        HttpRequest request = buildRequest(method, path, body);
        ApiException last = null;
        for (int attempt = 1; attempt <= maxAttempts; attempt++) {
            try {
                HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
                int status = response.statusCode();
                Map<String, Object> parsed = parse(response.body(), status);
                if (status < 400 || (status >= 400 && status < 500 && status != 408 && status != 429)) {
                    if (status >= 400) {
                        throw new ApiException(describe(parsed, status), status);
                    }
                    return parsed;
                }
                last = new ApiException(describe(parsed, status), status);
            } catch (IOException error) {
                last = new ApiException("Sem comunicação com " + baseUri + ": " + error.getMessage(), 0, error);
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
                throw new ApiException("Chamada interrompida", 0, error);
            }
            if (attempt < maxAttempts) {
                sleep(firstBackoff.multipliedBy(1L << (attempt - 1)));
            }
        }
        throw last;
    }

    private HttpRequest buildRequest(String method, String path, Object body) {
        HttpRequest.Builder builder = HttpRequest.newBuilder(baseUri.resolve(path))
                .timeout(Duration.ofSeconds(10))
                .header("Accept", "application/json")
                .header("User-Agent", "engine-repair-line-simulator/1.0");
        if (!token.isEmpty()) {
            builder.header("Authorization", "Bearer " + token);
        }
        if (body == null) {
            return builder.method(method, HttpRequest.BodyPublishers.noBody()).build();
        }
        try {
            String payload = json.writeValueAsString(body);
            return builder.header("Content-Type", "application/json")
                    .method(method, HttpRequest.BodyPublishers.ofString(payload, StandardCharsets.UTF_8))
                    .build();
        } catch (JsonProcessingException error) {
            throw new ApiException("Não foi possível serializar o JSON: " + error.getOriginalMessage(), 0, error);
        }
    }

    private Map<String, Object> parse(String text, int status) {
        if (text == null || text.isBlank()) {
            return Map.of();
        }
        try {
            return json.readValue(text, MAP);
        } catch (JsonProcessingException error) {
            throw new ApiException("Resposta não é JSON (HTTP " + status + ")", status, error);
        }
    }

    private static String describe(Map<String, Object> body, int status) {
        Object code = body.getOrDefault("resultCode", "HTTP_" + status);
        Object message = body.getOrDefault("message", "");
        return "HTTP " + status + " " + code + (String.valueOf(message).isEmpty() ? "" : ": " + message);
    }

    private static void sleep(Duration duration) {
        try {
            Thread.sleep(duration.toMillis());
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
        }
    }
}
