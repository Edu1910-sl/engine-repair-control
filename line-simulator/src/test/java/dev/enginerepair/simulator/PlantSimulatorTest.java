package dev.enginerepair.simulator;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.UUID;
import org.junit.jupiter.api.Test;

class PlantSimulatorTest {

    /** API falsa que guarda o que foi enviado. */
    static final class RecordingApi implements IntegrationApi {
        final List<Map<String, Object>> snapshots = new ArrayList<>();
        final List<Map<String, Object>> deviations = new ArrayList<>();
        List<OpenEngine> open = List.of();

        @Override
        public Map<String, Object> postSnapshot(Map<String, Object> snapshot) {
            snapshots.add(snapshot);
            return Map.of("success", true);
        }

        @Override
        public Map<String, Object> postDeviation(Map<String, Object> deviation) {
            deviations.add(deviation);
            return Map.of("success", true, "resultCode", "OK", "action", "OPENED");
        }

        @Override
        public List<OpenEngine> openEngines() {
            return open;
        }
    }

    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-12-21T12:00:00Z"), ZoneOffset.UTC);

    @Test
    void tickPublishesCompleteSnapshot() {
        RecordingApi api = new RecordingApi();
        PlantSimulator simulator = new PlantSimulator(api, DeviationCatalog.load(), new Random(7), CLOCK, 0.0);
        simulator.tick(Duration.ofSeconds(5));
        assertEquals(1, api.snapshots.size());
        Map<String, Object> snapshot = api.snapshots.get(0);
        assertEquals("LINE_SIMULATOR", snapshot.get("source"));
        assertEquals("2026-12-21T12:00:00Z", snapshot.get("readAt"));
        Map<?, ?> lines = (Map<?, ?>) snapshot.get("lines");
        assertTrue(lines.containsKey("BASE") && lines.containsKey("FINAL"));
        Map<?, ?> sequence = (Map<?, ?>) snapshot.get("sequence");
        assertEquals(PlantSimulator.SEQUENCE_TAKT_SECONDS, sequence.get("taktSeconds"));
        assertEquals(PlantSimulator.QUEUE_SIZE, ((List<?>) sequence.get("queue")).size());
        assertTrue(api.deviations.isEmpty());
    }

    @Test
    void heldEnginesAppearInQueueAsMechanic() {
        RecordingApi api = new RecordingApi();
        api.open = List.of(new OpenEngine(1, "MT26000001", "IN_REPAIR"), new OpenEngine(2, "MT26000002", "NOK"));
        PlantSimulator simulator = new PlantSimulator(api, DeviationCatalog.load(), new Random(7), CLOCK, 0.0);
        simulator.tick(Duration.ofSeconds(5));
        int position = simulator.queue().positionOf("MT26000001");
        assertTrue(position >= 35 && position <= 95, "posição " + position);
        assertEquals(-1, simulator.queue().positionOf("MT26000002"));
    }

    @Test
    void deviationHasIdempotencyKeyDerivedFromRecordId() {
        RecordingApi api = new RecordingApi();
        PlantSimulator simulator = new PlantSimulator(api, DeviationCatalog.load(), new Random(11), CLOCK, 1.0);
        simulator.tick(Duration.ofSeconds(5));
        assertEquals(1, api.deviations.size());
        Map<String, Object> deviation = api.deviations.get(0);
        String recordId = (String) deviation.get("sourceRecordId");
        assertEquals(Uuid5.of(Uuid5.NAMESPACE_URL, "engine-repair/simulator/" + recordId),
                UUID.fromString((String) deviation.get("idempotencyKey")));
        String serial = (String) deviation.get("engineSerial");
        assertNotNull(serial);
        assertTrue(serial.matches("[A-Z0-9]{6,15}"), serial);
        assertTrue(DeviationCatalog.load().origins().contains(deviation.get("origin")));
    }

    @Test
    void sameSeedProducesSameSequence() {
        RecordingApi first = new RecordingApi();
        RecordingApi second = new RecordingApi();
        new PlantSimulator(first, DeviationCatalog.load(), new Random(99), CLOCK, 0.5).tick(Duration.ofSeconds(5));
        new PlantSimulator(second, DeviationCatalog.load(), new Random(99), CLOCK, 0.5).tick(Duration.ofSeconds(5));
        assertEquals(first.snapshots, second.snapshots);
        assertEquals(first.deviations, second.deviations);
    }
}
