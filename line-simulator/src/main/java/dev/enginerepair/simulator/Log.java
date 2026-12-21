package dev.enginerepair.simulator;

import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;

/** Log mínimo no console (stdout para info, stderr para avisos), sempre em UTF-8. */
final class Log {

    private static final DateTimeFormatter FORMAT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private static final PrintStream OUT = new PrintStream(new FileOutputStream(FileDescriptor.out), true, StandardCharsets.UTF_8);
    private static final PrintStream ERR = new PrintStream(new FileOutputStream(FileDescriptor.err), true, StandardCharsets.UTF_8);

    private Log() {
    }

    static void info(String message) {
        OUT.println(LocalDateTime.now().format(FORMAT) + " INFO  " + message);
    }

    static void warn(String message) {
        ERR.println(LocalDateTime.now().format(FORMAT) + " WARN  " + message);
    }

    /** Texto sem prefixo (ajuda, saída JSON do modo --once). */
    static void plain(String text) {
        OUT.println(text);
    }

    static void plainErr(String text) {
        ERR.println(text);
    }
}
