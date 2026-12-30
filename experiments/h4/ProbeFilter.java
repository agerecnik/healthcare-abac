package healthcare;

import ca.uhn.fhir.parser.StrictErrorHandler;
import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.hl7.fhir.r4.model.Resource;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Collections;
import java.util.List;
import java.util.UUID;

import static healthcare.Authorization.json;

// Only the isolated test network has access. Clinical requests reach HAPI's servlet.
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class ProbeFilter implements Filter {
    private Storage storage;
    private volatile boolean ready;

    @EventListener
    public void start(ApplicationReadyEvent event) throws IOException {
        storage = event.getApplicationContext().getBean(Storage.class);
        var parser = storage.fhir.newJsonParser().setParserErrorHandler(new StrictErrorHandler());
        for (var item : json.readTree(Files.readString(Path.of("/private/resources.json")))) {
            var resource = (Resource) parser.parseResource(item.toString());
            storage.validate(resource);
            storage.dao(resource.fhirType()).update(resource);
        }
        ready = true;
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
            throws IOException, ServletException {
        var http = (HttpServletRequest) request;
        var reply = (HttpServletResponse) response;
        String path = http.getRequestURI();
        if (!ready || path.equals("/health")) {
            reply.setStatus(ready ? 200 : 503);
            return;
        }
        reply.setHeader("Cache-Control", "no-store");
        boolean reader = path.equals("/attributes");
        try {
            if (Collections.list(http.getHeaders("Authorization")).size() != 1) {
                throw new Refused(401);
            }
            var auth = new Authorization(http.getHeader("Authorization"), reader);
            if (reader && http.getMethod().equals("POST")) {
                reply.setContentType("application/json");
                reply.getWriter().write(storage.attributes(json.readTree(http.getInputStream())).toString());
                return;
            }
            if (!path.equals("/fhir") && !path.startsWith("/fhir/")) {
                throw new Refused(403);
            }
            var prefer = Collections.list(http.getHeaders("Prefer"));
            if (!prefer.isEmpty() && !prefer.equals(List.of("return=representation"))) {
                throw new Refused(403);
            }
            var trace = new Probe(auth, !prefer.isEmpty());
            http.setAttribute(Probe.class.getName(), trace);
            String id = UUID.randomUUID().toString();
            reply.setHeader("X-H4-Trace", id);
            try {
                chain.doFilter(request, response);
            } finally {
                Files.writeString(Path.of("/faults", id), String.join(" ", trace.events));
            }
        } catch (Refused e) {
            reply.setStatus(e.getStatusCode());
        }
    }
}
