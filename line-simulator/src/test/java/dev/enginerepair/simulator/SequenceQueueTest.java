package dev.enginerepair.simulator;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

class SequenceQueueTest {

    private static SequenceQueue queue(int size) {
        AtomicInteger counter = new AtomicInteger();
        return new SequenceQueue(size, () -> String.format("Q%05d", counter.incrementAndGet()));
    }

    @Test
    void advanceReleasesFirstEngineAndKeepsSize() {
        SequenceQueue queue = queue(5);
        assertEquals("Q00001", queue.advance());
        assertEquals(5, queue.size());
        assertEquals(1, queue.positionOf("Q00002"));
        assertEquals(5, queue.positionOf("Q00006"));
    }

    @Test
    void heldEngineKeepsItsSlotAndMovesForward() {
        SequenceQueue queue = queue(10);
        queue.syncHeld(List.of("HELD01"), () -> 6);
        assertEquals(6, queue.positionOf("HELD01"));
        assertEquals(10, queue.size());
        queue.advance();
        queue.advance();
        assertEquals(4, queue.positionOf("HELD01"));
        for (int i = 0; i < 20; i++) {
            queue.advance();
        }
        // Retido nunca sai da fila: chega na posição 1 e espera a liberação.
        assertEquals(1, queue.positionOf("HELD01"));
        assertTrue(queue.isHeld("HELD01"));
    }

    @Test
    void releasedEngineReturnsToLineAndLeaves() {
        SequenceQueue queue = queue(4);
        queue.syncHeld(List.of("HELD01"), () -> 1);
        queue.syncHeld(List.of(), () -> 1);
        assertFalse(queue.isHeld("HELD01"));
        assertEquals("HELD01", queue.advance());
    }

    @Test
    void jsonHasContiguousPositionsAndLocal() {
        SequenceQueue queue = queue(6);
        queue.syncHeld(List.of("HELD01"), () -> 3);
        List<Map<String, Object>> json = queue.toJson();
        for (int i = 0; i < json.size(); i++) {
            assertEquals(i + 1, json.get(i).get("position"));
        }
        assertEquals(SequenceQueue.LOCAL_HOLD, json.get(2).get("local"));
        assertEquals(SequenceQueue.LOCAL_LINE, json.get(0).get("local"));
    }
}
