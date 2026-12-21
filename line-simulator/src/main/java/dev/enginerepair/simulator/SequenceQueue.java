package dev.enginerepair.simulator;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.IntSupplier;
import java.util.function.Supplier;

/**
 * Fila de sequenciamento: posição 1 é a próxima a ser liberada para a linha.
 *
 * <p>A cada takt da sequência sai o primeiro motor que NÃO está retido e um motor novo
 * entra no fim. Motores retidos na mecânica/teste mantêm a vaga e vão andando para a
 * frente: é essa distância até a posição alvo que vira a "LIBERAÇÃO PARA SEQUÊNCIA".
 */
public final class SequenceQueue {

    public static final String LOCAL_LINE = "LINHA";
    public static final String LOCAL_HOLD = "MECANICA/TESTE";

    private final List<String> serials = new ArrayList<>();
    private final Set<String> held = new HashSet<>();
    private final Supplier<String> newSerial;
    private final int size;

    public SequenceQueue(int size, Supplier<String> newSerial) {
        if (size < 2) {
            throw new IllegalArgumentException("A fila precisa de pelo menos 2 posições");
        }
        this.size = size;
        this.newSerial = newSerial;
        for (int i = 0; i < size; i++) {
            serials.add(newSerial.get());
        }
    }

    /** Um takt da sequência: devolve o motor liberado para a linha (ou null se todos estiverem retidos). */
    public String advance() {
        for (int index = 0; index < serials.size(); index++) {
            String serial = serials.get(index);
            if (!held.contains(serial)) {
                serials.remove(index);
                serials.add(newSerial.get());
                return serial;
            }
        }
        return null;
    }

    /**
     * Sincroniza com os motores retidos (visitas EM REPARO / AGUARDANDO TESTE).
     * Motor retido que ainda não está na fila ganha uma vaga em {@code insertPosition};
     * motor liberado volta a ser LINHA e segue a fila normalmente.
     */
    public void syncHeld(Collection<String> heldSerials, IntSupplier insertPosition) {
        held.retainAll(heldSerials);
        for (String serial : heldSerials) {
            if (!serials.contains(serial)) {
                int index = Math.max(0, Math.min(insertPosition.getAsInt() - 1, serials.size() - 1));
                serials.add(index, serial);
                trimTail();
            }
            held.add(serial);
        }
    }

    private void trimTail() {
        for (int index = serials.size() - 1; index >= 0 && serials.size() > size; index--) {
            if (!held.contains(serials.get(index))) {
                serials.remove(index);
            }
        }
    }

    public int positionOf(String serial) {
        int index = serials.indexOf(serial);
        return index < 0 ? -1 : index + 1;
    }

    public boolean isHeld(String serial) {
        return held.contains(serial);
    }

    public int size() {
        return serials.size();
    }

    /** Motor da linha (não retido) escolhido pelo índice - usado para sortear desvios. */
    public String lineSerialAt(int index) {
        List<String> line = serials.stream().filter(serial -> !held.contains(serial)).toList();
        return line.isEmpty() ? null : line.get(Math.floorMod(index, line.size()));
    }

    public List<Map<String, Object>> toJson() {
        List<Map<String, Object>> items = new ArrayList<>(serials.size());
        for (int index = 0; index < serials.size(); index++) {
            String serial = serials.get(index);
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("engineSerial", serial);
            item.put("position", index + 1);
            item.put("local", held.contains(serial) ? LOCAL_HOLD : LOCAL_LINE);
            items.add(item);
        }
        return items;
    }
}
