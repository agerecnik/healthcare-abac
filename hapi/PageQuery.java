package healthcare;

import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.rest.api.RestSearchParameterTypeEnum;
import ca.uhn.fhir.rest.api.server.IBundleProvider;
import ca.uhn.fhir.rest.api.server.SystemRequestDetails;
import ca.uhn.fhir.rest.server.util.ISearchParamRegistry;
import org.hl7.fhir.r4.model.IdType;

import java.util.Arrays;
import java.util.Map;
import java.util.UUID;

import static ca.uhn.fhir.rest.server.util.ISearchParamRegistry.SearchParamLookupContextEnum.SEARCH;
import static healthcare.Authorization.json;

// A continuation keeps HAPI's typed criteria, never the request, its decisions or its resources.
record PageQuery(String type, String id, boolean history, int count, SearchParameterMap filters) {
    static final int DEFAULT_COUNT = 20;
    static final int MAX_COUNT = 100;
    static final int MAX_CANDIDATES = 500;

    static int validate(ISearchParamRegistry registry, String type, boolean history, Map<String, String[]> params) {
        int count = DEFAULT_COUNT;
        for (var entry : params.entrySet()) {
            String name = entry.getKey();
            String[] values = entry.getValue();
            if (name.equals("_count")) {
                if (values.length != 1 || !values[0].matches("[1-9][0-9]?|100")) {
                    throw new Refused(400);
                }
                count = Integer.parseInt(values[0]);
                continue;
            }
            if (history || Arrays.stream(values).anyMatch(String::isBlank)) {
                throw new Refused(400);
            }
            if (name.equals("_include") || name.equals("_revinclude")) {
                for (String value : values) {
                    validateInclude(registry, type, value, name.equals("_revinclude"));
                }
            } else if (!name.matches("_id|[a-z][A-Za-z0-9-]*")
                    || registry.getActiveSearchParam(type, name, SEARCH) == null) {
                throw new Refused(400);
            }
        }
        return count;
    }

    private static void validateInclude(ISearchParamRegistry registry, String type, String value, boolean reverse) {
        if (!value.matches("[A-Z][A-Za-z0-9]*:[a-z][A-Za-z0-9-]*")) {
            throw new Refused(400);
        }
        var parts = value.split(":");
        var parameter = registry.getActiveSearchParam(parts[0], parts[1], SEARCH);
        if (!reverse && !parts[0].equals(type) || parameter == null
                || parameter.getParamType() != RestSearchParameterTypeEnum.REFERENCE) {
            throw new Refused(400);
        }
    }

    static void authorize(Authorization auth, String type, String id, boolean history) {
        var scope = json.createObjectNode();
        if (type != null) {
            scope.put("resourceType", type);
        }
        if (id != null) {
            scope.put("resourceId", id);
        }
        auth.scope = UUID.randomUUID().toString();
        auth.require(history ? "history" : "search", scope);
    }

    // Expand references only after selecting the authorized matches.
    static SearchParameterMap matches(SearchParameterMap filters) {
        filters.setIncludes(null);
        filters.setRevIncludes(null);
        return filters.setCount(MAX_CANDIDATES + 1).setLoadSynchronousUpTo(MAX_CANDIDATES + 1);
    }

    IBundleProvider execute(Storage storage) {
        var request = new SystemRequestDetails();
        if (!history) {
            return storage.dao(type).search(matches(filters.clone()), request);
        }
        if (type == null) {
            return storage.daos.getSystemDao().history(null, null, null, request);
        }
        if (id == null) {
            return storage.dao(type).history(null, null, null, request);
        }
        return storage.dao(type).history(new IdType(type, id), null, null, null, request);
    }
}
