package healthcare;

import com.fasterxml.jackson.databind.node.ObjectNode;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.springframework.stereotype.Component;

import static healthcare.Authorization.*;

@Component
public class WriteChecks {
    private final Storage storage;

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

    WriteChecks(Storage storage) {
        this.storage = storage;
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
