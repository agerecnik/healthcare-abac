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
            compareArray(changes, path, oldValue, newValue);
        } else {
            String operation = "replace";
            if (oldValue.isMissingNode()) {
                operation = "add";
            } else if (newValue.isMissingNode()) {
                operation = "remove";
            }
            record(changes, path, operation);
        }
    }

    private static void compareArray(ArrayNode changes, String path, JsonNode before, JsonNode after) {
        if (before.size() == after.size()) {
            String movement = detectMovement(before, after);
            if (movement != null) {
                record(changes, path, movement);
                return;
            }
            for (int i = 0; i < before.size(); i++) {
                compare(changes, path + "[" + i + "]", before.get(i), after.get(i));
            }
            return;
        }

        // A single run of insertions or removals leaves the rest of the array unchanged.
        // If edits overlap the shift, a grant on individual descendants is insufficient.
        int common = Math.min(before.size(), after.size());
        int start = 0;
        while (start < common && before.get(start).equals(after.get(start))) {
            start++;
        }
        for (int i = 1; i <= common - start; i++) {
            if (!before.get(before.size() - i).equals(after.get(after.size() - i))) {
                record(changes, path, "replace");
                return;
            }
        }
        String operation = after.size() > before.size() ? "add" : "remove";
        int count = Math.abs(after.size() - before.size());
        for (int i = start; i < start + count; i++) {
            record(changes, path + "[" + i + "]", operation);
        }
    }

    private static String detectMovement(JsonNode oldValue, JsonNode newValue) {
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
