package dev.enginerepair.simulator;

/** Falha ao falar com o backend (rede, HTTP de erro ou JSON inválido). */
public final class ApiException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    private final int status;

    public ApiException(String message, int status, Throwable cause) {
        super(message, cause);
        this.status = status;
    }

    public ApiException(String message, int status) {
        this(message, status, null);
    }

    /** Status HTTP da resposta (0 quando não houve resposta). */
    public int status() {
        return status;
    }
}
