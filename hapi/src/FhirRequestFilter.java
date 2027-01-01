package healthcare;

import ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException;
import ca.uhn.fhir.util.UrlUtil;
import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.context.annotation.Lazy;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.Lock;
import java.util.concurrent.locks.ReentrantReadWriteLock;

import static healthcare.Authorization.*;

@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class FhirRequestFilter implements Filter {
    static final String JSON_PATCH = "application/json-patch+json";
    static final int MAX_QUERY_LENGTH = 4096;

    private final FhirConfiguration configuration;
    private final Storage storage;
    // Readers need spare database connections for callbacks. Reserve separate admission for writers.
    private final Semaphore readSlots = new Semaphore(4);
    private final Semaphore writeSlots = new Semaphore(8);
    final ReentrantReadWriteLock clinicalLock = new ReentrantReadWriteLock(true);

    FhirRequestFilter(FhirConfiguration configuration, @Lazy Storage storage) {
        this.configuration = configuration;
        this.storage = storage;
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain) throws IOException {
        var http = (HttpServletRequest) request;
        var reply = (HttpServletResponse) response;
        reply.setCharacterEncoding("UTF-8");
        reply.setHeader("Cache-Control", "no-store");
        try {
            if (!configuration.isReady()) {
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
            var auth = new Authorization(configuration.abac, http.getHeader("Authorization"), reader);
            if (reader && http.getMethod().equals("POST")) {
                reply.setContentType("application/json");
                reply.getWriter().write(storage.attributes(json.readTree(body(http, 4096))).toString());
                return;
            }
            validateClinicalRequest(http);
            boolean form = "POST".equals(http.getMethod()) && path.endsWith("/_search");
            boolean read = "GET".equals(http.getMethod()) || form;
            var slots = read ? readSlots : writeSlots;
            Lock lock = read ? clinicalLock.readLock() : clinicalLock.writeLock();
            if (!slots.tryAcquire()) {
                throw new Refused(503);
            }
            boolean acquired = false;
            try {
                acquired = lock.tryLock(15, TimeUnit.SECONDS);
                if (!acquired) {
                    throw new Refused(503);
                }
                http.setAttribute(Authorization.class.getName(), auth);
                chain.doFilter(form ? searchForm(http) : http, response);
                // Keep the checked version stable until the response is released.
                reply.flushBuffer();
            } finally {
                if (acquired) {
                    lock.unlock();
                }
                slots.release();
            }
        } catch (Exception e) {
            // End an interrupted wait here. Re-interrupting Tomcat can close the socket before it sends the 503.
            int status = e instanceof InterruptedException ? 503 : 400;
            if (e instanceof BaseServerResponseException failure) {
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

    private void validateClinicalRequest(HttpServletRequest request) {
        String path = request.getRequestURI();
        String base = configuration.basePath;
        String method = request.getMethod();
        String query = request.getQueryString();
        if (!base.equals(request.getServletPath()) || (!path.startsWith(base + "/") && !path.equals(base))
                || query != null && !method.equals("GET")
                || !List.of("GET", "POST", "PUT", "DELETE", "PATCH").contains(method)) {
            throw new Refused(403);
        }
        if (query != null && query.length() > MAX_QUERY_LENGTH) {
            throw new Refused(400);
        }
        // Reject overrides that can change the operation or the representation after authorization.
        for (var header : List.of("X-HTTP-Method-Override", "X-Method-Override", "If-None-Exist",
                "If-None-Match", "If-Modified-Since", "If-Unmodified-Since", "Range", "Content-Encoding",
                "Content-Location", "X-Rewrite-History", "X-Retry-On-Version-Conflict", "X-Upsert-Existence-Check",
                "X-Transaction-Semantics")) {
            if (request.getHeader(header) != null) {
                throw new Refused(400);
            }
        }
        if (Collections.list(request.getHeaders("If-Match")).size() > 1) {
            throw new Refused(400);
        }
    }

    // Compare the raw route after the verified servlet prefix, before any URL decoding.
    static String clinicalPath(HttpServletRequest request) {
        return request.getRequestURI().substring(request.getServletPath().length());
    }

    // Bound the bytes before servlet form parsing, including requests without Content-Length.
    private static HttpServletRequest searchForm(HttpServletRequest http) throws IOException {
        if (!contentType(http).equals("application/x-www-form-urlencoded")) {
            throw new Refused(415);
        }
        var params = UrlUtil.parseQueryString(new String(body(http, MAX_QUERY_LENGTH), StandardCharsets.UTF_8));
        return new HttpServletRequestWrapper(http) {
            @Override
            public Map<String, String[]> getParameterMap() {
                return params;
            }
        };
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
