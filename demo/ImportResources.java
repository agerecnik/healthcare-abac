package healthcare;

import ca.uhn.fhir.parser.StrictErrorHandler;
import org.hl7.fhir.r4.model.Resource;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

@Component
class ImportResources {
    // Clinical POST assigns IDs and PUT cannot create. Load fixed IDs while
    // FhirRequestFilter still refuses every request, before FhirConfiguration.
    @EventListener
    @Order(Ordered.HIGHEST_PRECEDENCE)
    void start(ApplicationReadyEvent event) throws IOException {
        var marker = Path.of("/data/initialized");
        if (Files.exists(marker)) {
            return;
        }
        var storage = event.getApplicationContext().getBean(Storage.class);
        var parser = storage.fhir.newJsonParser().setParserErrorHandler(new StrictErrorHandler());
        var rows = Authorization.json.readTree(Files.readString(Path.of("/private/resources.json")));
        if (!rows.isArray() || rows.isEmpty()) {
            throw new IllegalStateException("Missing demo resources");
        }
        for (var item : rows) {
            var resource = (Resource) parser.parseResource(item.toString());
            storage.validate(resource);
            storage.dao(resource.fhirType()).update(resource);
        }
        Files.createFile(marker);
    }
}
