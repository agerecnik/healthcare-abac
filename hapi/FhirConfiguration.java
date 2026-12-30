package healthcare;

import ca.uhn.fhir.parser.StrictErrorHandler;
import ca.uhn.fhir.rest.api.PreferReturnEnum;
import ca.uhn.fhir.rest.server.RestfulServer;
import org.hl7.fhir.r4.model.Resource;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import static healthcare.Authorization.json;

@Component
class FhirConfiguration {
    private volatile boolean ready;

    boolean isReady() {
        return ready;
    }

    // FhirProviders binds during server creation. Install the clinical hooks only
    // after importing the fixtures, while the request filter still refuses access.
    @EventListener
    void start(ApplicationReadyEvent event) throws IOException {
        var beans = event.getApplicationContext();
        var server = beans.getBean(RestfulServer.class);
        var storage = beans.getBean(Storage.class);
        var pages = beans.getBean(AuthorizedPages.class);
        var checks = beans.getBean(WriteChecks.class);
        importDemoResources(storage);

        server.setPagingProvider(pages.paging);
        server.setDefaultPreferReturn(PreferReturnEnum.MINIMAL);
        server.getFhirContext().setParserErrorHandler(new StrictErrorHandler());
        server.getFhirContext().getParserOptions().setStripVersionsFromReferences(false);
        var interceptors = server.getInterceptorService();
        if (!interceptors.registerInterceptor(pages)
                || !interceptors.registerInterceptor(new FhirAuthorization(storage, checks))) {
            throw new IllegalStateException("FHIR authorization registration failed");
        }
        ready = true;
    }

    private static void importDemoResources(Storage storage) throws IOException {
        var marker = Path.of("/data/initialized");
        if (Files.exists(marker)) {
            return;
        }
        var parser = storage.fhir.newJsonParser().setParserErrorHandler(new StrictErrorHandler());
        for (var item : json.readTree(Files.readString(Path.of("/private/resources.json")))) {
            var resource = (Resource) parser.parseResource(item.toString());
            storage.validate(resource);
            storage.dao(resource.fhirType()).update(resource);
        }
        Files.createFile(marker);
    }
}
