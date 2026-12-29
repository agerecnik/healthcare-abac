package healthcare;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.annotation.Lazy;
import org.springframework.context.event.EventListener;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.ReentrantLock;

import static healthcare.Authorization.*;

@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class FhirInterceptor implements Filter {
    @Autowired @Lazy Storage storage;
    @Autowired @Lazy Interactions interactions;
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
        ready = true;
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain) throws IOException {
        var http = (HttpServletRequest) request;
        var reply = (HttpServletResponse) response;
        reply.setCharacterEncoding("UTF-8");
        reply.setContentType("application/fhir+json");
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
                    || http.getQueryString() != null && !http.getMethod().equals("GET")) {
                throw new Refused(403);
            }
            for (var header : List.of("X-HTTP-Method-Override", "X-Method-Override", "If-None-Exist",
                    "If-None-Match", "If-Modified-Since", "If-Unmodified-Since", "Range")) {
                if (http.getHeader(header) != null) {
                    throw new Refused(400);
                }
            }
            if (Collections.list(http.getHeaders("If-Match")).size() > 1) {
                throw new Refused(400);
            }
            String method = http.getMethod();
            String url = path.substring(5);
            if (http.getQueryString() != null) {
                url += "?" + http.getQueryString();
            }
            JsonNode data = null;
            if (List.of("POST", "PUT", "PATCH").contains(method)) {
                var content = http.getContentType() == null ? "" : http.getContentType().split(";")[0];
                if (method.equals("POST") && url.matches("/[A-Z][A-Za-z0-9]*/_search")
                        && content.equals("application/x-www-form-urlencoded")) {
                    method = "GET";
                    url = url.substring(0, url.lastIndexOf('/')) + "?" +
                            new String(body(http, 4096), java.nio.charset.StandardCharsets.UTF_8);
                } else if (method.equals("PATCH") ? !content.equals("application/json-patch+json")
                        : !List.of("application/json", "application/fhir+json").contains(content)) {
                    throw new Refused(415);
                } else {
                    data = json.readTree(body(http, 1024 * 1024));
                }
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
                var result = interactions.execute(auth, method, url, data, http.getHeader("If-Match"),
                        "return=representation".equals(http.getHeader("Prefer")));
                reply.setStatus(result.status());
                if (result.etag() != null) {
                    reply.setHeader("ETag", result.etag());
                }
                if (result.location() != null) {
                    reply.setHeader("Location", "/fhir/" + result.location());
                }
                if (result.body() != null) {
                    reply.getWriter().write(result.body().toString());
                }
                reply.flushBuffer();
            } finally {
                if (clinicalLock.isHeldByCurrentThread()) {
                    clinicalLock.unlock();
                }
                clinical.release();
            }
        } catch (Exception e) {
            int status = e instanceof Refused refusal ? refusal.status : 400;
            if (e instanceof ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException failure) {
                status = failure.getStatusCode();
            }
            reply.setStatus(status);
            reply.getWriter().write("""
                {"resourceType":"OperationOutcome","issue":[{"severity":"error","code":"forbidden"}]}
                """);
        }
    }

    private byte[] body(HttpServletRequest request, int limit) throws IOException {
        var bytes = request.getInputStream().readNBytes(limit + 1);
        if (bytes.length > limit) {
            throw new Refused(413);
        }
        return bytes;
    }
}
