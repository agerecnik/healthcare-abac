package healthcare;

import ca.uhn.fhir.parser.StrictErrorHandler;
import ca.uhn.fhir.rest.api.PreferReturnEnum;
import ca.uhn.fhir.rest.server.RestfulServer;
import org.springframework.beans.factory.config.BeanPostProcessor;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.boot.web.servlet.ServletRegistrationBean;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.util.List;

@Component
class FhirConfiguration implements BeanPostProcessor {
    final URI abac = abacUrl();
    final String basePath;
    private volatile boolean ready;

    FhirConfiguration() {
        Health.port();
        String path = System.getenv().getOrDefault("FHIR_BASE_PATH", "");
        if (!path.matches("(/[A-Za-z0-9_-]+)+/?") || path.matches("/(health|attributes)(/.*)?")) {
            throw new IllegalArgumentException("FHIR_BASE_PATH must be an absolute path outside /health and /attributes");
        }
        basePath = path.replaceFirst("/$", "");
    }

    private static URI abacUrl() {
        String value = System.getenv().getOrDefault("ABAC_URL", "");
        try {
            URI url = URI.create(value);
            if (("http".equals(url.getScheme()) || "https".equals(url.getScheme()))
                    && url.getHost() != null && url.getUserInfo() == null && !url.getAuthority().endsWith(":")
                    && url.getPort() != 0 && url.getPort() <= 65535
                    && url.getQuery() == null && url.getFragment() == null
                    && url.getRawPath().matches("(/(?!\\.{1,2}(/|$))[A-Za-z0-9._~-]+)*/?")) {
                return URI.create(value.endsWith("/") ? value : value + "/");
            }
        } catch (IllegalArgumentException ignored) {
            // URI syntax errors can include credentials from a malformed setting.
        }
        throw new IllegalArgumentException("ABAC_URL must be an HTTP or HTTPS base URL without credentials, query or fragment");
    }

    // The pinned starter sets a literal mapping. Change only that registration before Tomcat starts.
    @Override
    public Object postProcessBeforeInitialization(Object bean, String name) {
        if (bean instanceof ServletRegistrationBean<?> registration && registration.getServlet() instanceof RestfulServer) {
            registration.setUrlMappings(List.of(basePath + "/*"));
        }
        return bean;
    }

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
