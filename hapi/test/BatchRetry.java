package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import static ca.uhn.fhir.interceptor.api.Pointcut.STORAGE_TRANSACTION_WRITE_OPERATIONS_PRE;

// Only the isolated test image includes this hook.
@Component
public class BatchRetry {
    @Hook(STORAGE_TRANSACTION_WRITE_OPERATIONS_PRE)
    public void failOnceAfterPreparation() throws IOException {
        if (Files.deleteIfExists(Path.of("/faults/batch-retry"))) {
            // HAPI's DaoFailureUtil recognizes tag-storage failures by table name.
            throw new IllegalStateException("Simulated HFJ_TAG_DEF failure");
        }
    }
}
