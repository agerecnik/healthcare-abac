package healthcare;

import ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

class Refused extends BaseServerResponseException {
    Refused(int status) {
        super(status, "FHIR request refused");
    }

    static int safeStatus(int status) {
        return status == 404 || status == 410 ? 403 : status;
    }
}

class Authorization {
    static final ObjectMapper json = new ObjectMapper()
            .enable(com.fasterxml.jackson.databind.DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS)
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    static final JsonNode config;
    private static final String key;
    private static final HttpClient client = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(2)).build();
    private static final String base = System.getenv().getOrDefault("ABAC_URL", "http://abac:3000");

    static {
        try {
            config = json.readTree(Files.readString(Path.of("/config/attributes.json")));
            key = Files.readString(Path.of("/private/key"));
        } catch (IOException e) {
            throw new ExceptionInInitializerError(e);
        }
    }

    final String token;
    private final long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(30);
    private int remainingDecisions = 1500;
    JsonNode pendingTypes;

    Authorization(String token, boolean reader) {
        if (token == null || !token.startsWith("Bearer ")) {
            throw new Refused(401);
        }
        this.token = token;
        var reply = call("authenticate", json.createObjectNode().put("reader", reader));
        if (!reply.path("authenticated").isBoolean() || !reply.path("authenticated").booleanValue()) {
            throw new Refused(401);
        }
    }

    private JsonNode call(String endpoint, ObjectNode body) {
        long remaining = deadline - System.nanoTime();
        if (remaining <= 0 || --remainingDecisions < 0) {
            throw new Refused(503);
        }
        var id = UUID.randomUUID().toString();
        body.put("requestId", id);
        var request = HttpRequest.newBuilder(URI.create(base + "/v1/" + endpoint))
                .header("Authorization", token)
                .header("X-Server", "hapi")
                .header("X-Server-Key", key)
                .header("Content-Type", "application/json")
                .timeout(Duration.ofNanos(Math.min(remaining, TimeUnit.SECONDS.toNanos(10))))
                .POST(HttpRequest.BodyPublishers.ofString(body.toString())).build();
        try {
            // The private ABAC endpoint always sends a fixed-size JSON response.
            var response = client.send(request, info -> {
                long length = info.headers().firstValueAsLong("Content-Length").orElse(-1);
                if (length <= 0 || length > 1024 || info.headers().firstValue("Transfer-Encoding").isPresent()) {
                    return HttpResponse.BodySubscribers.replacing(new byte[0]);
                }
                return HttpResponse.BodySubscribers.ofByteArray();
            });
            if (response.statusCode() == 401) {
                throw new Refused(401);
            }
            var mime = response.headers().firstValue("Content-Type").orElse("").split(";", 2)[0].trim();
            if (response.statusCode() != 200 || !mime.equalsIgnoreCase("application/json")) {
                throw new Refused(503);
            }
            var reply = json.readTree(response.body());
            if (reply == null || reply.size() != 2 || !id.equals(reply.path("requestId").textValue())) {
                throw new Refused(503);
            }
            return reply;
        } catch (IOException | InterruptedException e) {
            System.err.println(id + " " + endpoint + " failed " + e.getClass().getSimpleName());
            throw new Refused(503);
        }
    }

    boolean canRead(ObjectNode resource, String lookupScope) {
        return allowed("read", target(resource), json.createObjectNode(), lookupScope);
    }

    void require(String action, ObjectNode resource) {
        require(action, resource, json.createObjectNode(), null);
    }

    void require(String action, ObjectNode resource, ObjectNode context, String scope) {
        if (!allowed(action, resource, context, scope)) {
            throw new Refused(403);
        }
    }

    private boolean allowed(String action, ObjectNode resource, ObjectNode context, String scope) {
        var body = json.createObjectNode().put("action", "fhir." + action);
        body.set("resource", resource);
        body.set("context", context);
        if (scope != null) {
            body.put("scope", scope);
        }
        if (pendingTypes != null) {
            body.set("pendingTypes", pendingTypes);
        }
        String decision = call("authorize", body).path("decision").asText();
        return switch (decision) {
            case "PERMIT" -> true;
            case "DENY" -> false;
            default -> throw new Refused(503);
        };
    }

    // Traverse arrays in place so paired values, e.g. Coding.system and code, stay together.
    static JsonNode select(JsonNode value, JsonNode paths) {
        var fields = json.createObjectNode();
        for (var field : paths) {
            copy(value, fields, field.asText().split("\\.", 2));
        }
        return fields;
    }

    private static void copy(JsonNode source, ObjectNode output, String[] path) {
        var field = path[0];
        var value = source.get(field);
        if (value == null) {
            return;
        }
        if (path.length == 1) {
            output.set(field, value);
            return;
        }
        String[] rest = path[1].split("\\.", 2);
        if (value.isArray()) {
            var items = output.withArray(field);
            for (int i = 0; i < value.size(); i++) {
                if (items.size() <= i) {
                    items.addObject();
                }
                copy(value.get(i), (ObjectNode) items.get(i), rest);
            }
        } else {
            copy(value, output.withObjectProperty(field), rest);
        }
    }

    static ObjectNode target(JsonNode resource) {
        var type = resource.path("resourceType").asText();
        var target = json.createObjectNode().put("resourceType", type);
        target.put("resourceId", resource.path("id").asText());
        target.put("versionId", resource.path("meta").path("versionId").asText());
        target.set("currentResource", select(resource, config.path("fields").path(type)));
        return target;
    }
}
