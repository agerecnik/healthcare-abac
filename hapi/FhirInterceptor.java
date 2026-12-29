package healthcare;

import ca.uhn.fhir.parser.StrictErrorHandler;
import ca.uhn.fhir.rest.api.PreferReturnEnum;
import ca.uhn.fhir.rest.server.RestfulServer;
import ca.uhn.fhir.util.UrlUtil;
import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.annotation.Lazy;
import org.springframework.context.event.EventListener;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.ReentrantLock;

import static healthcare.Authorization.*;

@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class FhirInterceptor implements Filter {
    @Autowired @Lazy Storage storage;
    @Autowired @Lazy Interactions interactions;
    @Autowired private ObjectProvider<RestfulServer> servers;
    @Autowired @Lazy WriteChecks checks;
    @Autowired private ObjectProvider<AuthorizedPages> pages;
    private final Semaphore clinical = new Semaphore(12);
    private final ReentrantLock clinicalLock = new ReentrantLock(true);
    private volatile boolean ready;

    @EventListener(ApplicationReadyEvent.class)
    public void start() throws IOException {
        var marker = Path.of("/data/initialized");
        if (!Files.exists(marker)) {
            for (var item : json.readTree(Files.readString(Path.of("/private/resources.json")))) {
                storage.dao(item.get("resourceType").asText()).update(storage.parse(item));
            }
            Files.createFile(marker);
        }
        var server = servers.getObject();
        server.setPagingProvider(pages.getObject().paging);
        server.setDefaultPreferReturn(PreferReturnEnum.MINIMAL);
        server.getFhirContext().setParserErrorHandler(new StrictErrorHandler());
        server.getFhirContext().getParserOptions().setStripVersionsFromReferences(false);
        if (!server.getInterceptorService().registerInterceptor(new DirectAuthorization(storage, checks))) {
            throw new IllegalStateException("FHIR authorization registration failed");
        }
        ready = true;
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain) throws IOException {
        var http = (HttpServletRequest) request;
        var reply = (HttpServletResponse) response;
        reply.setCharacterEncoding("UTF-8");
        reply.setHeader("Cache-Control", "no-store");
        try {
            if (!ready) {
                throw new Refused(503);
            }
            String path = http.getRequestURI();
            if (path.equals("/health")) {
                reply.setStatus(200);
                return;
            }
            boolean reader = path.equals("/attributes");
            if (Collections.list(http.getHeaders("Authorization")).size() != 1) {
                throw new Refused(401);
            }
            var auth = new Authorization(http.getHeader("Authorization"), reader);
            if (reader && http.getMethod().equals("POST")) {
                reply.setContentType("application/json");
                reply.getWriter().write(storage.attributes(json.readTree(body(http, 4096))).toString());
                return;
            }
            if ((!path.startsWith("/fhir/") && !path.equals("/fhir"))
                    || http.getQueryString() != null && !http.getMethod().equals("GET")
                    || !List.of("GET", "POST", "PUT", "DELETE", "PATCH").contains(http.getMethod())) {
                throw new Refused(403);
            }
            if (http.getQueryString() != null && http.getQueryString().length() > 4096) {
                throw new Refused(400);
            }
            for (var header : List.of("X-HTTP-Method-Override", "X-Method-Override", "If-None-Exist",
                    "If-None-Match", "If-Modified-Since", "If-Unmodified-Since", "Range", "Content-Encoding",
                    "Content-Location", "X-Rewrite-History", "X-Retry-On-Version-Conflict", "X-Upsert-Existence-Check")) {
                if (http.getHeader(header) != null) {
                    throw new Refused(400);
                }
            }
            if (Collections.list(http.getHeaders("If-Match")).size() > 1) {
                throw new Refused(400);
            }
            if (!clinical.tryAcquire()) {
                throw new Refused(503);
            }
            // Reserve capacity for reader callbacks. Hold the clinical lock until
            // the response is released so no writer can change the checked version.
            try {
                if (!clinicalLock.tryLock(15, TimeUnit.SECONDS)) {
                    throw new Refused(503);
                }
                if ("POST".equals(http.getMethod()) && (path.equals("/fhir") || path.equals("/fhir/"))) {
                    bundle(http, reply, auth);
                } else {
                    http.setAttribute(Authorization.class.getName(), auth);
                    boolean form = "POST".equals(http.getMethod()) && path.endsWith("/_search");
                    chain.doFilter(form ? searchForm(http) : http, response);
                }
                reply.flushBuffer();
            } finally {
                if (clinicalLock.isHeldByCurrentThread()) {
                    clinicalLock.unlock();
                }
                clinical.release();
            }
        } catch (Exception e) {
            int status = 400;
            if (e instanceof ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException failure) {
                status = failure.getStatusCode();
            }
            if (reply.isCommitted()) {
                throw new IOException(e);
            }
            reply.resetBuffer();
            reply.setContentType("application/fhir+json");
            reply.setStatus(status);
            reply.getWriter().write("""
                {"resourceType":"OperationOutcome","issue":[{"severity":"error","code":"forbidden"}]}
                """);
        }
    }

    // Bound the bytes before servlet form parsing, including requests without Content-Length.
    private static HttpServletRequest searchForm(HttpServletRequest http) throws IOException {
        if (!contentType(http).equals("application/x-www-form-urlencoded")) {
            throw new Refused(415);
        }
        var params = UrlUtil.parseQueryString(new String(body(http, 4096), StandardCharsets.UTF_8));
        return new HttpServletRequestWrapper(http) {
            @Override
            public Map<String, String[]> getParameterMap() {
                return params;
            }
        };
    }

    // Phase 5 will move the root Bundle endpoint to HAPI.
    private void bundle(HttpServletRequest http, HttpServletResponse reply, Authorization auth)
            throws IOException {
        if (!List.of("application/json", "application/fhir+json").contains(contentType(http))) {
            throw new Refused(415);
        }
        var data = json.readTree(body(http, 1024 * 1024));
        var result = interactions.execute(auth, "POST", "", data, http.getHeader("If-Match"),
                "return=representation".equals(http.getHeader("Prefer")));
        reply.setStatus(result.status());
        reply.setContentType("application/fhir+json");
        reply.getWriter().write(result.body().toString());
    }

    static String contentType(HttpServletRequest http) {
        return http.getContentType() == null ? "" : http.getContentType().split(";", 2)[0].trim();
    }

    static byte[] body(HttpServletRequest request, int limit) throws IOException {
        var bytes = request.getInputStream().readNBytes(limit + 1);
        if (bytes.length > limit) {
            throw new Refused(413);
        }
        return bytes;
    }
}
