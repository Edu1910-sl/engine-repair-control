package dev.enginerepair.simulator;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {

    @Test
    void readsEnvironmentDefaults() {
        SimulatorConfig config = Main.parse(new String[0], Map.of(
                "ERC_BASE_URL", "http://web:8000",
                "ERC_INTEGRATION_TOKEN", "abc",
                "SIM_INTERVAL_SECONDS", "3",
                "SIM_SEED", "42"));
        assertEquals("http://web:8000", config.baseUrl());
        assertEquals(Duration.ofSeconds(3), config.interval());
        assertEquals(42L, config.seed());
    }

    @Test
    void argumentsOverrideEnvironment() {
        SimulatorConfig config = Main.parse(
                new String[]{"--base-url", "http://localhost:9000", "--token", "t", "--deviation-rate", "0.5", "--once"},
                Map.of("ERC_BASE_URL", "http://web:8000"));
        assertEquals("http://localhost:9000", config.baseUrl());
        assertEquals(0.5, config.deviationRate());
        assertTrue(config.once());
    }

    @Test
    void rejectsMissingTokenAndBadValues() {
        assertThrows(IllegalArgumentException.class, () -> Main.parse(new String[0], Map.of()));
        assertThrows(IllegalArgumentException.class,
                () -> Main.parse(new String[]{"--token", "t", "--deviation-rate", "2"}, Map.of()));
        assertThrows(IllegalArgumentException.class, () -> Main.parse(new String[]{"--nope"}, Map.of()));
    }
}
