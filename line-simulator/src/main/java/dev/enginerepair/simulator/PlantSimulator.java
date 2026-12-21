package dev.enginerepair.simulator;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Random;

/**
 * Chão de fábrica simulado.
 *
 * <ul>
 *   <li>linha BASE (estações QG1/QG2) e linha FINAL, cada uma com takt e cronômetro do ciclo;</li>
 *   <li>fila de sequenciamento com takt de 150 s, onde motores na mecânica ficam retidos;</li>
 *   <li>desvios de qualidade sorteados para motores da linha (ou, às vezes, para um motor
 *       que já tem visita aberta - o backend soma a ocorrência na mesma visita).</li>
 * </ul>
 *
 * <p>Cada {@link #tick(Duration)} publica uma leitura completa na API de integração.
 */
public final class PlantSimulator {

    static final int SEQUENCE_TAKT_SECONDS = 150;
    static final int QUEUE_SIZE = 110;
    static final String SOURCE_SYSTEM = "LINE_SIMULATOR";
    private static final Duration OPEN_ENGINES_REFRESH = Duration.ofSeconds(30);
    private static final DateTimeFormatter SERIAL_DAY = DateTimeFormatter.ofPattern("yyMMdd");

    private final IntegrationApi api;
    private final DeviationCatalog catalog;
    private final Random random;
    private final Clock clock;
    private final double deviationRate;
    private final String runId;
    private final LineState baseLine;
    private final LineState finalLine;
    private final SequenceQueue queue;
    private double sequenceRemaining;
    private long serialCounter;
    private long deviationCounter;
    private Instant lastOpenSync = Instant.EPOCH;
    private List<OpenEngine> openEngines = List.of();

    public PlantSimulator(IntegrationApi api, DeviationCatalog catalog, Random random, Clock clock, double deviationRate) {
        this.api = api;
        this.catalog = catalog;
        this.random = random;
        this.clock = clock;
        this.deviationRate = deviationRate;
        this.runId = Long.toString(clock.millis() / 1000L, 36).toUpperCase();
        this.serialCounter = random.nextInt(90_000);
        this.baseLine = new LineState(96, random);
        this.finalLine = new LineState(118, random);
        this.queue = new SequenceQueue(QUEUE_SIZE, this::nextSerial);
        this.sequenceRemaining = random.nextInt(SEQUENCE_TAKT_SECONDS) + 1;
    }

    /** Número de série de um motor novo na linha: SM + AAMMDD + contador (12 caracteres). */
    String nextSerial() {
        serialCounter = (serialCounter + 1) % 100_000;
        String day = OffsetDateTime.ofInstant(clock.instant(), ZoneOffset.UTC).format(SERIAL_DAY);
        return String.format("SM%s%05d", day, serialCounter);
    }

    /** Avança o relógio simulado, publica a leitura e, às vezes, um desvio. */
    public TickResult tick(Duration elapsed) {
        double seconds = elapsed.toMillis() / 1000.0;
        baseLine.tick(seconds, random);
        finalLine.tick(seconds, random);
        sequenceRemaining -= seconds;
        int released = 0;
        while (sequenceRemaining <= 0) {
            queue.advance();
            sequenceRemaining += SEQUENCE_TAKT_SECONDS;
            released++;
        }
        Instant now = clock.instant();
        if (Duration.between(lastOpenSync, now).compareTo(OPEN_ENGINES_REFRESH) >= 0) {
            syncOpenEngines(now);
        }
        Map<String, Object> snapshot = snapshot(now);
        api.postSnapshot(snapshot);
        Map<String, Object> deviation = null;
        Map<String, Object> deviationResult = null;
        if (random.nextDouble() < deviationRate) {
            deviation = nextDeviation(now);
            deviationResult = api.postDeviation(deviation);
        }
        return new TickResult(snapshot, deviation, deviationResult, released);
    }

    void syncOpenEngines(Instant now) {
        try {
            openEngines = api.openEngines();
            List<String> held = openEngines.stream().filter(OpenEngine::isHeld).map(OpenEngine::engineSerial).toList();
            // Motor que acabou de ir para a mecânica ganha uma vaga entre as posições 35 e 95.
            queue.syncHeld(held, () -> 35 + random.nextInt(61));
            lastOpenSync = now;
        } catch (ApiException error) {
            Log.warn("Não foi possível ler os motores abertos: " + error.getMessage());
        }
    }

    Map<String, Object> snapshot(Instant now) {
        Map<String, Object> lines = new LinkedHashMap<>();
        lines.put("BASE", baseLine.toJson());
        lines.put("FINAL", finalLine.toJson());
        Map<String, Object> sequence = new LinkedHashMap<>();
        sequence.put("running", true);
        sequence.put("taktSeconds", SEQUENCE_TAKT_SECONDS);
        sequence.put("remainingSeconds", (int) Math.ceil(sequenceRemaining));
        sequence.put("queue", queue.toJson());
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("source", SOURCE_SYSTEM);
        snapshot.put("readAt", isoUtc(now));
        snapshot.put("lines", lines);
        snapshot.put("sequence", sequence);
        return snapshot;
    }

    Map<String, Object> nextDeviation(Instant now) {
        String origin = catalog.randomOrigin(random);
        String serial;
        String engineType = catalog.randomEngineType(random);
        List<OpenEngine> nok = openEngines.stream().filter(engine -> "NOK".equals(engine.currentStatus())).toList();
        if (!nok.isEmpty() && random.nextDouble() < 0.2) {
            serial = nok.get(random.nextInt(nok.size())).engineSerial(); // segundo desvio no mesmo motor
        } else {
            serial = queue.lineSerialAt(random.nextInt(QUEUE_SIZE));
        }
        String recordId = "SIM-" + runId + "-" + (++deviationCounter);
        Map<String, Object> deviation = new LinkedHashMap<>();
        deviation.put("sourceSystem", SOURCE_SYSTEM);
        deviation.put("sourceRecordId", recordId);
        deviation.put("idempotencyKey", Uuid5.of(Uuid5.NAMESPACE_URL, "engine-repair/simulator/" + recordId).toString());
        deviation.put("engineSerial", serial);
        deviation.put("engineType", engineType);
        deviation.put("origin", origin);
        deviation.put("description", catalog.randomDefect(origin, random));
        deviation.put("detectedAt", isoUtc(now));
        return deviation;
    }

    SequenceQueue queue() {
        return queue;
    }

    static String isoUtc(Instant instant) {
        return DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(OffsetDateTime.ofInstant(instant, ZoneOffset.UTC));
    }

    /** Resultado de um ciclo: a leitura publicada, o desvio enviado e a resposta (se houve) e motores liberados. */
    public record TickResult(
            Map<String, Object> snapshot,
            Map<String, Object> deviation,
            Map<String, Object> deviationResult,
            int releasedEngines) {
    }
}
