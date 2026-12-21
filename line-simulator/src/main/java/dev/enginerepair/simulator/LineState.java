package dev.enginerepair.simulator;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Random;

/** Uma linha de montagem: takt (com pequena variação) e o cronômetro do ciclo atual. */
public final class LineState {

    private final double nominalTaktSeconds;
    private double taktSeconds;
    private double timeLeftSeconds;
    private boolean running = true;
    private int stoppedTicks;

    public LineState(double nominalTaktSeconds, Random random) {
        if (nominalTaktSeconds <= 0) {
            throw new IllegalArgumentException("takt deve ser positivo");
        }
        this.nominalTaktSeconds = nominalTaktSeconds;
        this.taktSeconds = vary(random);
        this.timeLeftSeconds = random.nextDouble() * taktSeconds;
    }

    private double vary(Random random) {
        return nominalTaktSeconds * (0.96 + random.nextDouble() * 0.08);
    }

    /** Avança o relógio; de vez em quando a linha para por alguns ciclos de leitura. */
    public void tick(double elapsedSeconds, Random random) {
        if (!running) {
            if (--stoppedTicks <= 0) {
                running = true;
            }
            return;
        }
        if (random.nextDouble() < 0.01) {
            running = false;
            stoppedTicks = 2 + random.nextInt(5);
            return;
        }
        timeLeftSeconds -= elapsedSeconds;
        while (timeLeftSeconds <= 0) {
            taktSeconds = vary(random);
            timeLeftSeconds += taktSeconds;
        }
    }

    public boolean running() {
        return running;
    }

    public double taktSeconds() {
        return taktSeconds;
    }

    public double timeLeftSeconds() {
        return timeLeftSeconds;
    }

    public Map<String, Object> toJson() {
        Map<String, Object> json = new LinkedHashMap<>();
        json.put("running", running);
        json.put("taktSeconds", Math.round(taktSeconds * 10.0) / 10.0);
        json.put("timeLeftSeconds", (int) Math.ceil(timeLeftSeconds));
        return json;
    }
}
