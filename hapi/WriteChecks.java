package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.interceptor.api.Pointcut;
import ca.uhn.fhir.interceptor.api.IInterceptorService;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.springframework.stereotype.Component;

import static healthcare.Authorization.*;

@Component
public class WriteChecks {
    private final Storage storage;
    // Only the old Bundle executor invokes DAOs without a clinical RequestDetails.
    private final ThreadLocal<Expected> active = new ThreadLocal<>();

    static class Expected {
        final String action;
        final ObjectNode current;
        final ObjectNode proposed;
        boolean checked;

        Expected(String action, ObjectNode current, ObjectNode proposed) {
            this.action = action;
            this.current = current;
            this.proposed = proposed;
        }
    }

    WriteChecks(Storage storage, IInterceptorService interceptors) {
        this.storage = storage;
        interceptors.registerInterceptor(this);
    }

    static String etag(ObjectNode resource) {
        return "W/\"" + resource.at("/meta/versionId").asText() + "\"";
    }

    static Expected authorize(Authorization auth, String action, ObjectNode current,
                              ObjectNode proposed, String ifMatch) {
        boolean matched = current != null && etag(current).equals(ifMatch);
        var resource = current == null ? json.createObjectNode() : target(current);
        var context = json.createObjectNode().put("versionMatched", matched);
        if (proposed != null) {
            String type = proposed.path("resourceType").asText();
            resource.put("resourceType", type);
            resource.set("proposedResource", select(proposed, config.path("fields").path(type)));
            if (current != null) {
                context.set("changedPaths", Changes.between(current, proposed));
            }
        }
        if (!auth.allowed(action, resource, context)) {
            throw new Refused(403);
        }
        if (ifMatch != null && !matched) {
            throw new Refused(412);
        }
        return new Expected(action, current, proposed);
    }

    void begin(Expected change) {
        active.set(change);
    }

    void end() {
        active.remove();
    }

    @Hook(Pointcut.STORAGE_PRECOMMIT_RESOURCE_CREATED)
    public void created(IBaseResource created) {
        check("create", null, created);
    }

    @Hook(Pointcut.STORAGE_PRECOMMIT_RESOURCE_UPDATED)
    public void updated(IBaseResource previous, IBaseResource updated) {
        check("update", previous, updated);
    }

    @Hook(Pointcut.STORAGE_PRESTORAGE_RESOURCE_DELETED)
    public void deleted(IBaseResource previous) {
        check("delete", previous, null);
    }

    private void check(String action, IBaseResource previous, IBaseResource next) {
        var change = active.get();
        if (change != null) {
            check(change, action, previous, next);
        }
    }

    void check(Expected change, String action, IBaseResource previous, IBaseResource next) {
        if (!change.action.equals(action) || change.checked) {
            throw new Refused(409);
        }
        if (previous != null) {
            var stored = storage.encode(previous);
            if (!Changes.effective(stored).equals(Changes.effective(change.current))
                    || !stored.at("/meta/versionId").equals(change.current.at("/meta/versionId"))) {
                throw new Refused(409);
            }
        }
        if (next != null) {
            verify(change, storage.encode(next));
        }
        change.checked = true;
    }

    static void verify(Expected change, ObjectNode stored) {
        var actual = Changes.effective(stored);
        if (change.current == null && !change.proposed.has("id")) {
            actual.remove("id");
        }
        if (!actual.equals(Changes.effective(change.proposed))) {
            throw new Refused(409);
        }
    }
}
