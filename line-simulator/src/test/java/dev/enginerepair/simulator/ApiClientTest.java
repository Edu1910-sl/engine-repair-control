package dev.enginerepair.simulator;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class ApiClientTest {

    private HttpServer server;
    private final List<String> authHeaders = new CopyOnWriteArrayList<>();
    private final List<String> bodies = new CopyOnWriteArrayList<>();
    private final AtomicInteger snapshotCalls = new AtomicInteger();

    @BeforeEach
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/v1/integration/line-snapshot", exchange -> {
            authHeaders.add(exchange.getRequestHeaders().getFirst("Authorization"));
            bodies.add(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            // Primeira chamada falha com 503: o cliente deve repetir.
            if (snapshotCalls.incrementAndGet() == 1) {
                respond(exchange, 503, "{\"success\":false,\"resultCode\":\"DATABASE_ERROR\"}");
            } else {
                respond(exchange, 200, "{\"success\":true,\"resultCode\":\"OK\",\"queueItems\":2}");
            }
        });
        server.createContext("/api/v1/integration/deviations", exchange ->
                respond(exchange, 400, "{\"success\":false,\"resultCode\":\"VALIDATION_ERROR\",\"message\":\"Descreva a ocorrência.\"}"));
        server.createContext("/api/v1/integration/open-engines", exchange ->
                respond(exchange, 200, "{\"available\":true,\"engines\":[{\"caseId\":7,\"engineSerial\":\"MT26000007\",\"currentStatus\":\"IN_REPAIR\"}]}"));
        server.start();
    }

    @AfterEach
    void stop() {
        server.stop(0);
    }

    private static void respond(com.sun.net.httpserver.HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream output = exchange.getResponseBody()) {
            output.write(bytes);
        }
    }

    private ApiClient client() {
        return new ApiClient("http://127.0.0.1:" + server.getAddress().getPort() + "/", "segredo-teste", 3, Duration.ofMillis(10));
    }

    @Test
    void retriesServerErrorsAndSendsBearerToken() {
        Map<String, Object> result = client().postSnapshot(Map.of("source", "TESTE"));
        assertEquals(true, result.get("success"));
        assertEquals(2, snapshotCalls.get());
        assertEquals(List.of("Bearer segredo-teste", "Bearer segredo-teste"), authHeaders);
        assertTrue(bodies.get(0).contains("\"source\":\"TESTE\""));
    }

    @Test
    void doesNotRetryValidationErrors() {
        ApiException error = assertThrows(ApiException.class, () -> client().postDeviation(Map.of("engineSerial", "X")));
        assertEquals(400, error.status());
        assertTrue(error.getMessage().contains("VALIDATION_ERROR"));
    }

    @Test
    void parsesOpenEngines() {
        List<OpenEngine> engines = client().openEngines();
        assertEquals(1, engines.size());
        assertEquals(new OpenEngine(7, "MT26000007", "IN_REPAIR"), engines.get(0));
        assertTrue(engines.get(0).isHeld());
    }

    @Test
    void reportsUnreachableBackend() {
        ApiClient unreachable = new ApiClient("http://127.0.0.1:1", "x", 2, Duration.ofMillis(5));
        ApiException error = assertThrows(ApiException.class, unreachable::openEngines);
        assertEquals(0, error.status());
    }
}
