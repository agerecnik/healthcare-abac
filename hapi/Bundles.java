package healthcare;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static healthcare.Authorization.*;

class Bundles {
    private final Interactions interactions;
    private final TransactionTemplate transactions;
    private final Map<String, String> references = new HashMap<>();

    Bundles(Interactions interactions, TransactionTemplate transactions) {
        this.interactions = interactions;
        this.transactions = transactions;
    }

    Result process(Authorization auth, JsonNode bundle, boolean representation) {
        String kind = bundle.path("type").asText();
        JsonNode entries = bundle.path("entry");
        if (!"Bundle".equals(bundle.path("resourceType").asText())
                || !List.of("transaction", "batch").contains(kind)
                || !entries.isArray() || entries.isEmpty() || entries.size() > 50) {
            throw new Refused(400);
        }
        auth.require("bundle", json.createObjectNode().put("bundleType", kind));
        var response = json.createObjectNode().put("resourceType", "Bundle").put("type", kind + "-response");
        var output = response.putArray("entry");
        if (kind.equals("batch")) {
            for (var entry : entries) {
                try {
                    output.add(run(auth, entry, representation));
                } catch (Exception e) {
                    int status = e instanceof Refused refusal ? refusal.status : 400;
                    output.addObject().putObject("response").put("status", String.valueOf(status));
                }
            }
        } else {
            // Callback readers see committed data. They must fail if they would
            // depend on a resource type being changed in this transaction.
            var pending = json.createArrayNode();
            for (var entry : entries) {
                var request = entry.path("request");
                if (!request.path("method").asText().equals("GET")) {
                    pending.addObject().put("type", request.path("url").asText().split("/", -1)[0])
                            .put("method", request.path("method").asText());
                }
                if (entry.has("fullUrl")) {
                    String name = entry.get("fullUrl").asText();
                    if (!name.matches("urn:uuid:[a-fA-F0-9-]{36}") || references.containsKey(name)) {
                        throw new Refused(400);
                    }
                    references.put(name, null);
                }
            }
            auth.pendingTypes = pending;
            transactions.executeWithoutResult(status -> {
                // A failed explicit GET must abort even the writes that came before it.
                var waiting = new ArrayList<Integer>();
                for (int i = 0; i < entries.size(); i++) {
                    output.addNull();
                    if (!entries.get(i).at("/request/method").asText().equals("GET")) {
                        waiting.add(i);
                    }
                }
                while (!waiting.isEmpty()) {
                    int count = waiting.size();
                    waiting.removeIf(index -> {
                        var entry = entries.get(index);
                        if (!resolveReferences(entry.path("resource"))) {
                            return false;
                        }
                        var result = run(auth, entry, representation);
                        output.set(index, result);
                        if (entry.has("fullUrl")) {
                            String location = result.at("/response/location").asText();
                            references.put(entry.get("fullUrl").asText(), location.split("/_history/")[0]);
                        }
                        return true;
                    });
                    if (waiting.size() == count) {
                        throw new Refused(400);
                    }
                }
                for (int i = 0; i < entries.size(); i++) {
                    if (output.get(i).isNull()) {
                        output.set(i, run(auth, entries.get(i), representation));
                    }
                }
            });
        }
        return new Result(200, response);
    }

    private boolean resolveReferences(JsonNode node) {
        if (node instanceof ObjectNode object && node.path("reference").asText().startsWith("urn:uuid:")) {
            String reference = references.get(node.get("reference").asText());
            if (reference == null) {
                return false;
            }
            object.put("reference", reference);
        }
        for (var child : node) {
            if (!resolveReferences(child)) {
                return false;
            }
        }
        return true;
    }

    private ObjectNode run(Authorization auth, JsonNode entry, boolean representation) {
        var request = entry.path("request");
        String method = request.path("method").asText();
        String url = request.path("url").asText();
        JsonNode resource = entry.path("resource");
        if (url.isEmpty() || url.startsWith("/") || "Bundle".equals(resource.path("resourceType").asText())
                || request.has("ifNoneExist") || request.has("ifNoneMatch") || request.has("ifModifiedSince")
                || request.has("ifMatch") && !request.get("ifMatch").isTextual()
                || !List.of("GET", "POST", "DELETE", "PATCH", "PUT").contains(method)) {
            throw new Refused(400);
        }
        if (method.equals("PATCH")) {
            if (!resource.path("resourceType").asText().equals("Binary")
                    || !resource.path("contentType").asText().equals("application/json-patch+json")) {
                throw new Refused(415);
            }
            try {
                resource = json.readTree(Base64.getDecoder().decode(resource.path("data").asText()));
            } catch (Exception e) {
                throw new Refused(400);
            }
        }
        var result = interactions.execute(auth, method, "/" + url, resource,
                request.path("ifMatch").textValue(), representation);
        var row = json.createObjectNode();
        var details = row.putObject("response").put("status", String.valueOf(result.status()));
        if (result.location() != null) {
            details.put("location", result.location());
        }
        if (result.etag() != null) {
            details.put("etag", result.etag());
        }
        if (result.body() != null) {
            row.set("resource", result.body());
        }
        return row;
    }
}
