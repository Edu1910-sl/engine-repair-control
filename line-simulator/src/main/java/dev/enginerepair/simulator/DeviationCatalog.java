package dev.enginerepair.simulator;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Random;

/** Desvios fictícios por origem e tipos de motor (resources/deviations.json). */
public final class DeviationCatalog {

    private final Map<String, List<String>> defectsByOrigin;
    private final List<String> engineTypes;

    public DeviationCatalog(Map<String, List<String>> defectsByOrigin, List<String> engineTypes) {
        if (defectsByOrigin.isEmpty() || engineTypes.isEmpty()) {
            throw new IllegalArgumentException("Catálogo de desvios vazio");
        }
        this.defectsByOrigin = Collections.unmodifiableMap(new LinkedHashMap<>(defectsByOrigin));
        this.engineTypes = List.copyOf(engineTypes);
    }

    public static DeviationCatalog load() {
        try (InputStream input = DeviationCatalog.class.getResourceAsStream("/deviations.json")) {
            if (input == null) {
                throw new IllegalStateException("deviations.json não encontrado no classpath");
            }
            JsonNode root = new ObjectMapper().readTree(input);
            Map<String, List<String>> origins = new LinkedHashMap<>();
            root.path("origins").properties().forEach(entry -> {
                List<String> defects = new ArrayList<>();
                entry.getValue().forEach(item -> defects.add(item.asText()));
                if (!defects.isEmpty()) {
                    origins.put(entry.getKey(), defects);
                }
            });
            List<String> types = new ArrayList<>();
            root.path("engineTypes").forEach(item -> types.add(item.asText()));
            return new DeviationCatalog(origins, types);
        } catch (IOException error) {
            throw new UncheckedIOException("Não foi possível ler deviations.json", error);
        }
    }

    public List<String> origins() {
        return List.copyOf(defectsByOrigin.keySet());
    }

    public String randomOrigin(Random random) {
        List<String> origins = origins();
        return origins.get(random.nextInt(origins.size()));
    }

    public String randomDefect(String origin, Random random) {
        List<String> defects = defectsByOrigin.getOrDefault(origin, defectsByOrigin.values().iterator().next());
        return defects.get(random.nextInt(defects.size()));
    }

    public String randomEngineType(Random random) {
        return engineTypes.get(random.nextInt(engineTypes.size()));
    }
}
