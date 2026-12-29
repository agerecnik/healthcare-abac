package healthcare;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.util.HashSet;
import java.util.HashMap;
import java.util.List;

import static healthcare.Authorization.json;

class Changes {
    static ObjectNode effective(ObjectNode resource) {
        var result = resource.deepCopy();
        if (result.get("meta") instanceof ObjectNode meta) {
            meta.remove(List.of("versionId", "lastUpdated"));
            if (meta.isEmpty()) {
                result.remove("meta");
            }
        }
        return result;
    }

    static ArrayNode between(ObjectNode current, ObjectNode proposed) {
        var changes = json.createArrayNode();
        compare(changes, "", effective(current), effective(proposed));
        return changes;
    }

    private static void compare(ArrayNode changes, String path, JsonNode oldValue, JsonNode newValue) {
        if (oldValue.equals(newValue)) {
            return;
        }
        if (oldValue.isObject() && newValue.isObject()) {
            var names = new HashSet<String>();
            oldValue.fieldNames().forEachRemaining(names::add);
            newValue.fieldNames().forEachRemaining(names::add);
            for (var name : names) {
                String child = path.isEmpty() ? name : path + "." + name;
                compare(changes, child, oldValue.path(name), newValue.path(name));
            }
        } else if (oldValue.isArray() && newValue.isArray()) {
            int common = Math.min(oldValue.size(), newValue.size());
            int start = 0;
            while (start < common && oldValue.get(start).equals(newValue.get(start))) {
                start++;
            }
            int suffix = 0;
            while (suffix < common - start && oldValue.get(oldValue.size() - suffix - 1)
                    .equals(newValue.get(newValue.size() - suffix - 1))) {
                suffix++;
            }
            // Ambiguous moves and insertions with edits cannot safely be described
            // as changes to individual descendants at their old indexes.
            if (oldValue.size() != newValue.size() && start + suffix < common) {
                record(changes, path, "replace");
                return;
            }
            if (oldValue.size() == newValue.size()) {
                var operation = movement(oldValue, newValue);
                if (operation != null) {
                    record(changes, path, operation);
                    return;
                }
            }
            for (int i = start; i < Math.max(oldValue.size(), newValue.size()) - suffix; i++) {
                String item = path + "[" + i + "]";
                if (i >= common - suffix) {
                    record(changes, item, newValue.size() > oldValue.size() ? "add" : "remove");
                } else {
                    compare(changes, item, oldValue.get(i), newValue.get(i));
                }
            }
        } else {
            record(changes, path, oldValue.isMissingNode() ? "add" : newValue.isMissingNode() ? "remove" : "replace");
        }
    }

    private static String movement(JsonNode oldValue, JsonNode newValue) {
        var displaced = new HashMap<JsonNode, Integer>();
        var replacements = new HashMap<JsonNode, Integer>();
        for (int i = 0; i < oldValue.size(); i++) {
            if (!oldValue.get(i).equals(newValue.get(i))) {
                displaced.merge(oldValue.get(i), 1, Integer::sum);
                replacements.merge(newValue.get(i), 1, Integer::sum);
            }
        }
        if (displaced.equals(replacements)) {
            return "reorder";
        }
        // A move plus an edit is a replacement, never a pure reorder grant.
        return displaced.keySet().stream().anyMatch(replacements::containsKey) ? "replace" : null;
    }

    private static void record(ArrayNode changes, String path, String operation) {
        if (changes.size() >= 1000) {
            throw new Refused(413);
        }
        var field = path.split("[.\\[]", 2)[0];
        changes.addObject().put("path", path).put("field", field).put("operation", operation);
    }
}
