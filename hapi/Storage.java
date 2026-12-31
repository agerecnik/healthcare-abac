package healthcare;

import ca.uhn.fhir.context.FhirContext;
import ca.uhn.fhir.jpa.api.config.JpaStorageSettings;
import ca.uhn.fhir.jpa.api.dao.DaoRegistry;
import ca.uhn.fhir.jpa.api.dao.IFhirResourceDao;
import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.rest.api.server.IBundleProvider;
import ca.uhn.fhir.rest.api.server.SystemRequestDetails;
import ca.uhn.fhir.rest.server.exceptions.ResourceNotFoundException;
import ca.uhn.fhir.rest.server.exceptions.ResourceGoneException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.IdType;
import org.hl7.fhir.r4.model.Resource;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;

import static healthcare.Authorization.*;

@Component
class Storage {
    static final int MAX_CANDIDATES = 500;
    final FhirContext fhir;
    final DaoRegistry daos;

    Storage(FhirContext fhir, DaoRegistry daos, JpaStorageSettings settings) {
        settings.setReuseCachedSearchResultsForMillis(0L);
        // Keep all native batch entries on the request thread under the clinical lock.
        settings.setBundleBatchPoolSize(1);
        this.fhir = fhir;
        this.daos = daos;
    }

    IFhirResourceDao<Resource> dao(String type) {
        return daos.getResourceDao(type);
    }

    void validate(IBaseResource resource) {
        // The strict parser detects unknown fields but accepts missing mandatory ones.
        for (var field : fhir.getResourceDefinition(resource).getChildren()) {
            if (field.getMin() > 0 && field.getAccessor().getValues(resource).isEmpty()) {
                throw new Refused(422);
            }
        }
    }

    ObjectNode encode(IBaseResource resource) {
        try {
            return (ObjectNode) json.readTree(fhir.newJsonParser().setStripVersionsFromReferences(false)
                    .encodeResourceToString(resource));
        } catch (Exception e) {
            throw new Refused(503);
        }
    }

    ObjectNode read(String type, String id) {
        try {
            return encode(dao(type).read(new IdType(type + "/" + id), new SystemRequestDetails()));
        } catch (ResourceNotFoundException | ResourceGoneException e) {
            return null;
        }
    }

    ObjectNode existing(String type, String id) {
        var row = read(type, id);
        if (row == null) {
            throw new Refused(403);
        }
        return row;
    }

    static List<IBaseResource> candidates(IBundleProvider source) {
        var rows = source.getResources(0, MAX_CANDIDATES + 1);
        if (rows.size() > MAX_CANDIDATES) {
            throw new Refused(503);
        }
        return rows;
    }

    // Private attribute searches and include expansion use the same bounded JPA query.
    List<IBaseResource> search(String type, String parameter, String value, SearchParameterMap includes) {
        var parameters = new SearchParameterMap().setLoadSynchronousUpTo(MAX_CANDIDATES + 1);
        var dao = dao(type);
        dao.translateRawParameters(Map.of(parameter, List.of(value)), parameters);
        if (includes != null) {
            parameters.setIncludes(includes.getIncludes());
            parameters.setRevIncludes(includes.getRevIncludes());
        }
        return candidates(dao.search(parameters, new SystemRequestDetails()));
    }

    JsonNode attributes(JsonNode request) {
        var lookup = config.path("lookups").path(request.path("name").asText());
        var type = lookup.path("type").asText();
        var value = request.path("value").asText();
        if (type.isEmpty() || value.isEmpty() || value.length() > 256 || value.matches(".*[,\\\\].*")) {
            throw new Refused(403);
        }
        List<ObjectNode> rows;
        if (lookup.has("parameter")) {
            rows = search(type, lookup.get("parameter").asText(), value, null).stream()
                    .map(this::encode).toList();
        } else {
            if (!value.matches(type + "/[A-Za-z0-9.-]{1,64}")) {
                throw new Refused(403);
            }
            var row = read(type, value.split("/")[1]);
            rows = row == null ? List.of() : List.of(row);
        }
        var result = json.createArrayNode();
        for (var row : rows) {
            var fields = (ObjectNode) select(row, lookup.path("fields"));
            fields.put("resourceType", type);
            fields.set("id", row.get("id"));
            result.add(fields);
        }
        return result;
    }
}
