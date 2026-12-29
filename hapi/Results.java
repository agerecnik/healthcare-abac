package healthcare;

import ca.uhn.fhir.model.api.ResourceMetadataKeyEnum;
import ca.uhn.fhir.rest.api.server.IBundleProvider;
import ca.uhn.fhir.rest.api.server.SystemRequestDetails;
import ca.uhn.fhir.rest.server.util.ISearchParamRegistry;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.hl7.fhir.r4.model.IdType;
import org.hl7.fhir.r4.model.Meta;
import org.hl7.fhir.r4.model.Parameters;
import org.springframework.stereotype.Component;

import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import static healthcare.Authorization.*;

@Component
class Results {
    private final Storage storage;
    private final ISearchParamRegistry searchParameters;

    private record Page(String token, String path, String query, Set<String> seen, Instant expires) {}
    private final Map<String, Page> pages = new LinkedHashMap<>();

    Results(Storage storage, ISearchParamRegistry searchParameters) {
        this.storage = storage;
        this.searchParameters = searchParameters;
    }

    Result get(Authorization auth, String url) {
        var parts = url.split("\\?", -1);
        String path = parts[0];
        String query = parts.length == 2 ? parts[1] : "";
        if (parts.length > 2 || !path.matches("/(_history|[A-Z][A-Za-z0-9]*(?:/_history|/[A-Za-z0-9.-]{1,64}(?:/(_history(/[0-9]+)?|\\$meta))?)?)")) {
            throw new Refused(403);
        }
        var segments = path.substring(1).split("/");
        boolean history = path.endsWith("/_history");
        String type = segments[0].equals("_history") ? null : segments[0];
        String id = segments.length >= 2 && !segments[1].equals("_history") ? segments[1] : null;
        if (id == null || history) {
            return page(auth, path, query, type, id, history);
        }
        if (!query.isEmpty()) {
            throw new Refused(400);
        }
        var current = storage.read(type, id);
        if (current == null) {
            throw new Refused(403);
        }
        if (path.endsWith("/$meta")) {
            auth.require("meta", target(current));
            var meta = storage.dao(type).metaGetOperation(Meta.class, new IdType(type, id), new SystemRequestDetails());
            var result = new Parameters();
            result.addParameter().setName("return").setValue(meta);
            return new Result(200, storage.encode(result));
        }
        if (segments.length == 4) {
            auth.require("history", target(current));
            auth.require("read", target(current));
            current = storage.read(type, id + "/_history/" + segments[3]);
            if (current == null) {
                throw new Refused(403);
            }
        }
        auth.require("read", target(current));
        return new Result(200, current, null, Interactions.etag(current));
    }

    private Result page(Authorization auth, String path, String query, String type, String id, boolean history) {
        var seen = new HashSet<String>();
        pages.values().removeIf(page -> page.expires().isBefore(Instant.now()));
        if (query.startsWith("_page=")) {
            var page = pages.get(query.substring(6));
            if (page == null || !auth.token.equals(page.token()) || !page.path().equals(path)) {
                throw new Refused(403);
            }
            seen.addAll(page.seen());
            query = page.query();
        }
        var filters = parseQuery(query);
        var count = filters.remove("_count");
        if (count != null && (count.size() != 1 || !count.get(0).matches("[1-9][0-9]?|100"))) {
            throw new Refused(400);
        }
        int limit = count == null ? 20 : Integer.parseInt(count.get(0));
        var includes = filters.remove("_include");
        var reverse = filters.remove("_revinclude");
        if (history && (!filters.isEmpty() || includes != null || reverse != null)) {
            throw new Refused(400);
        }
        for (var key : filters.keySet()) {
            if (!key.matches("_id|[a-z][A-Za-z0-9-]*") || searchParameters.getActiveSearchParam(type, key) == null) {
                throw new Refused(400);
            }
        }
        checkIncludes(type, includes, false);
        checkIncludes(type, reverse, true);
        var scope = json.createObjectNode();
        if (type != null) {
            scope.put("resourceType", type);
        }
        if (id != null) {
            scope.put("resourceId", id);
        }
        auth.scope = UUID.randomUUID().toString();
        try {
            auth.require(history ? "history" : "search", scope);
            List<ObjectNode> rows = history ? history(type, id) : storage.search(type, filters);
            var bundle = json.createObjectNode().put("resourceType", "Bundle").put("type", history ? "history" : "searchset");
            var entries = bundle.putArray("entry");
            var matches = new ArrayList<ObjectNode>();
            // Only issue a continuation after finding another visible match. Re-run
            // the original query and reauthorize on every page, even after edits.
            for (var row : rows) {
                String key = key(row, history);
                if (seen.contains(key) || !canRead(auth, row, history)) {
                    continue;
                }
                if (matches.size() == limit) {
                    var cursor = UUID.randomUUID().toString();
                    if (pages.size() >= 500) {
                        pages.remove(pages.keySet().iterator().next());
                    }
                    pages.put(cursor, new Page(auth.token, path, query, seen, Instant.now().plusSeconds(120)));
                    bundle.putArray("link").addObject().put("relation", "next").put("url", "/fhir" + path + "?_page=" + cursor);
                    break;
                }
                seen.add(key);
                matches.add(row);
                var entry = entries.addObject();
                entry.set("resource", row);
                if (history) {
                    entry.putObject("request").put("method", row.at("/meta/versionId").asText().equals("1") ? "POST" : "PUT")
                            .put("url", key(row, false));
                    entry.putObject("response").put("status", "200").put("etag", Interactions.etag(row));
                } else {
                    entry.putObject("search").put("mode", "match");
                }
            }
            if (includes != null || reverse != null) {
                var added = new HashSet<String>();
                int remaining = 500;
                for (var row : matches) {
                    added.add(key(row, false));
                }
                for (var match : matches) {
                    for (var row : storage.includes(type, match.get("id").asText(), includes, reverse)) {
                        if (--remaining < 0) {
                            throw new Refused(503);
                        }
                        if (added.add(key(row, false)) && canRead(auth, row, false)) {
                            var entry = entries.addObject();
                            entry.set("resource", row);
                            entry.putObject("search").put("mode", "include");
                        }
                    }
                }
            }
            if (entries.isEmpty()) {
                bundle.remove("entry");
            }
            return new Result(200, bundle);
        } finally {
            auth.scope = null;
        }
    }

    private boolean canRead(Authorization auth, ObjectNode row, boolean history) {
        if (history) {
            var current = storage.read(row.get("resourceType").asText(), row.get("id").asText());
            if (current == null || !auth.allowed("read", target(current), json.createObjectNode())) {
                return false;
            }
        }
        return auth.allowed("read", target(row), json.createObjectNode());
    }

    private String key(ObjectNode row, boolean history) {
        String path = row.get("resourceType").asText() + "/" + row.get("id").asText();
        return history ? path + "/_history/" + row.at("/meta/versionId").asText() : path;
    }

    private List<ObjectNode> history(String type, String id) {
        var request = new SystemRequestDetails();
        IBundleProvider provider;
        if (type == null) {
            provider = storage.daos.getSystemDao().history(null, null, null, request);
        } else if (id == null) {
            provider = storage.dao(type).history(null, null, null, request);
        } else {
            provider = storage.dao(type).history(new IdType(type, id), null, null, null, request);
        }
        var rows = provider.getResources(0, 501);
        if (rows.size() > 500) {
            throw new Refused(503);
        }
        return rows.stream().filter(row -> ResourceMetadataKeyEnum.DELETED_AT.get(row) == null)
                .map(storage::encode).toList();
    }

    private Map<String, List<String>> parseQuery(String query) {
        var filters = new HashMap<String, List<String>>();
        if (!query.isEmpty()) {
            if (query.length() > 4096) {
                throw new Refused(400);
            }
            for (String part : query.split("&", -1)) {
                var pair = part.split("=", 2);
                if (pair.length != 2 || pair[1].isEmpty()) {
                    throw new Refused(400);
                }
                String name = URLDecoder.decode(pair[0], StandardCharsets.UTF_8);
                filters.computeIfAbsent(name, k -> new ArrayList<>()).add(URLDecoder.decode(pair[1], StandardCharsets.UTF_8));
            }
        }
        return filters;
    }

    private void checkIncludes(String type, List<String> values, boolean reverse) {
        if (values == null) {
            return;
        }
        for (var value : values) {
            if (!value.matches("[A-Z][A-Za-z0-9]*:[a-z][A-Za-z0-9-]*")) {
                throw new Refused(400);
            }
            var parts = value.split(":");
            var parameter = searchParameters.getActiveSearchParam(parts[0], parts[1]);
            if ((!reverse && !parts[0].equals(type)) || parameter == null || !"REFERENCE".equals(parameter.getParamType().name())) {
                throw new Refused(400);
            }
        }
    }
}
