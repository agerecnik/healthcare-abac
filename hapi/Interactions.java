package healthcare;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.github.fge.jsonpatch.JsonPatch;
import org.hl7.fhir.r4.model.IdType;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import static healthcare.Authorization.*;

record Result(int status, JsonNode body, String location, String etag) {
    Result(int status, JsonNode body) {
        this(status, body, null, null);
    }
}

@Component
class Interactions {
    private final Storage storage;
    private final Results results;
    private final WriteChecks checks;
    private final TransactionTemplate transactions;

    Interactions(Storage storage, WriteChecks checks, TransactionTemplate transactions, Results results) {
        this.results = results;
        this.storage = storage;
        this.checks = checks;
        this.transactions = transactions;
    }

    Result execute(Authorization auth, String method, String path, JsonNode body,
                                String ifMatch, boolean representation) {
        if (method.equals("GET")) {
            return results.get(auth, path);
        }
        if (method.equals("POST") && (path.isEmpty() || path.equals("/")) && ifMatch == null) {
            return new Bundles(this, transactions).process(auth, body, representation);
        }
        if (!path.matches("/[A-Z][A-Za-z0-9]+(/[A-Za-z0-9.-]{1,64})?")) {
            throw new Refused(403);
        }
        var parts = path.split("/");
        String type = parts[1];
        String id = parts.length == 3 ? parts[2] : null;
        if (method.equals("POST") != (id == null)) {
            throw new Refused(403);
        }
        return transactions.execute(status -> write(auth, method, type, id, body, ifMatch, representation));
    }

    private ObjectNode existing(String type, String id) {
        var row = storage.read(type, id);
        if (row == null) {
            throw new Refused(403);
        }
        return row;
    }

    static String etag(JsonNode row) {
        return "W/\"" + row.at("/meta/versionId").asText() + "\"";
    }

    private Result write(Authorization auth, String method, String type, String id, JsonNode body,
                         String ifMatch, boolean representation) {
        String action = switch (method) {
            case "POST" -> "create";
            case "PUT", "PATCH" -> "update";
            case "DELETE" -> "delete";
            default -> throw new Refused(403);
        };
        var current = id == null ? null : existing(type, id);
        boolean matched = ifMatch != null && current != null && ifMatch.equals(etag(current));
        var resource = current == null ? json.createObjectNode().put("resourceType", type) : target(current);
        var context = json.createObjectNode().put("versionMatched", matched);
        ObjectNode proposed = null;
        if (!action.equals("delete")) {
            // A patch can test or copy stored values before its effective changes are known.
            if (method.equals("PATCH")) {
                auth.require("read", resource);
            }
            proposed = proposal(type, id, method, current, body);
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
        var change = new WriteChecks.Expected(action, current, proposed);
        var dao = storage.dao(type);
        var version = current == null ? null : current.at("/meta/versionId").asText();
        checks.begin(change);
        try {
            if (action.equals("delete")) {
                dao.delete(new IdType(type, id, version));
                if (!change.checked) {
                    throw new Refused(409);
                }
                return new Result(204, null);
            }
            var parsed = storage.parse(proposed);
            if (current != null) {
                parsed.setId(new IdType(type, id, version));
            }
            var outcome = current == null ? dao.create(parsed) : dao.update(parsed);
            if (!change.checked && !outcome.isNop()) {
                throw new Refused(409);
            }
            String storedId = outcome.getId().getIdPart();
            var stored = existing(type, storedId);
            WriteChecks.verify(change, stored);
            boolean disclose = representation && auth.allowed("read", target(stored), json.createObjectNode());
            return new Result(current == null ? 201 : 200, disclose ? stored : null,
                    type + "/" + storedId + "/_history/" + stored.at("/meta/versionId").asText(), etag(stored));
        } finally {
            checks.end();
        }
    }

    private ObjectNode proposal(String type, String id, String method, ObjectNode current, JsonNode input) {
        JsonNode body = input;
        if (method.equals("PATCH")) {
            try {
                body = JsonPatch.fromJson(input).apply(current.deepCopy());
            } catch (Exception e) {
                throw new Refused(400);
            }
        }
        if (!(body instanceof ObjectNode row) || !type.equals(row.path("resourceType").asText())
                || row.has("id") && !row.path("id").asText().equals(id)) {
            throw new Refused(400);
        }
        if (id != null) {
            row.put("id", id);
        }
        return storage.encode(storage.parse(row));
    }
}
