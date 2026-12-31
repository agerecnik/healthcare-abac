package healthcare;

import ca.uhn.fhir.parser.StrictErrorHandler;
import ca.uhn.fhir.rest.api.PreferReturnEnum;
import ca.uhn.fhir.rest.server.RestfulServer;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

@Component
class FhirConfiguration {
    private volatile boolean ready;

    boolean isReady() {
        return ready;
    }

    // Keep requests closed until all clinical hooks have been registered.
    @EventListener
    void start(ApplicationReadyEvent event) {
        var beans = event.getApplicationContext();
        var server = beans.getBean(RestfulServer.class);
        var storage = beans.getBean(Storage.class);
        var pages = beans.getBean(AuthorizedPages.class);

        server.setPagingProvider(pages.paging);
        server.setDefaultPreferReturn(PreferReturnEnum.MINIMAL);
        server.getFhirContext().setParserErrorHandler(new StrictErrorHandler());
        server.getFhirContext().getParserOptions().setStripVersionsFromReferences(false);
        var interceptors = server.getInterceptorService();
        if (!interceptors.registerInterceptor(pages)
                || !interceptors.registerInterceptor(new FhirAuthorization(storage))) {
            throw new IllegalStateException("FHIR authorization registration failed");
        }
        ready = true;
    }
}
