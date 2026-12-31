package healthcare;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.Set;
import java.util.concurrent.Semaphore;
import java.util.concurrent.locks.ReentrantLock;

// Each synchronous servlet request emits one event. The clinical request and its
// authenticated private callbacks run on separate workers with the same trace ID.
final class ReadTrace {
    private static final ThreadLocal<ObjectNode> current = new ThreadLocal<>();
    private static final Path log = Path.of("/faults/hapi.jsonl");
    static final Path serialized = Path.of("/faults/serialized");
    static final Semaphore slots = new Semaphore(12);
    static final ReentrantLock mutex = new ReentrantLock(true);

    static void start(String trace, boolean attribute) {
        if (trace != null && trace.matches("[0-9a-f]{16}")) {
            current.set(Authorization.json.createObjectNode().put("trace", trace)
                    .put("kind", attribute ? "provider" : "hapi").put("stage", "authentication")
                    .put("start", System.nanoTime()));
        }
    }

    static String id() {
        var row = current.get();
        return row == null ? "" : row.get("trace").asText();
    }

    static void stage(String stage) {
        if (current.get() != null) {
            current.get().put("stage", stage);
        }
    }

    static void number(String key, int value) {
        if (current.get() != null) {
            current.get().put(key, value);
        }
    }

    static void provider(String name) {
        stage("lookup");
        if (current.get() != null && Set.of("practitioner", "patientExists", "teams", "roles").contains(name)) {
            current.get().put("name", name);
        }
    }

    static void finish(int status) {
        var row = current.get();
        current.remove();
        if (row == null) {
            return;
        }
        row.put("ms", (System.nanoTime() - row.remove("start").asLong()) / 1_000_000);
        row.put("status", status);
        try {
            Files.writeString(log, row + "\n", StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (IOException e) {
            System.err.println("HAPI diagnostic event lost");
        }
    }
}
