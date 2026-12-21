package dev.enginerepair.simulator;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.UUID;
import org.junit.jupiter.api.Test;

class Uuid5Test {

    @Test
    void matchesPythonDocumentationVector() {
        // uuid.uuid5(uuid.NAMESPACE_DNS, 'python.org') na documentação do Python
        assertEquals(UUID.fromString("886313e1-3b8a-5372-9b90-0c9aee199e5d"), Uuid5.of(Uuid5.NAMESPACE_DNS, "python.org"));
    }

    @Test
    void matchesBackendDerivedKeys() {
        // Mesmos valores que o backend Django gera com uuid.uuid5(uuid.NAMESPACE_URL, ...)
        assertEquals(UUID.fromString("ea051f13-6037-5755-a4e5-314ab9edfe92"),
                Uuid5.of(Uuid5.NAMESPACE_URL, "engine-repair/auto-arrival/1/1"));
        assertEquals(UUID.fromString("8007411f-2d39-558a-8675-59b3ad92281c"),
                Uuid5.of(Uuid5.NAMESPACE_URL, "engine-repair/simulator/SIM-42-1"));
    }

    @Test
    void setsVersionAndVariant() {
        UUID value = Uuid5.of(Uuid5.NAMESPACE_URL, "qualquer coisa");
        assertEquals(5, value.version());
        assertEquals(2, value.variant());
    }
}
