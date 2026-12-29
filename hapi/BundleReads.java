package healthcare;

import ca.uhn.fhir.context.api.BundleInclusionRule;
import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.model.api.Include;
import ca.uhn.fhir.model.valueset.BundleTypeEnum;
import ca.uhn.fhir.rest.api.BundleLinks;
import ca.uhn.fhir.rest.api.server.SystemRequestDetails;
import ca.uhn.fhir.rest.server.RestfulServerUtils;
import ca.uhn.fhir.rest.server.util.ISearchParamRegistry;
import ca.uhn.fhir.util.UrlUtil;
import org.hl7.fhir.r4.model.IdType;
import org.hl7.fhir.r4.model.Meta;
import org.hl7.fhir.r4.model.Parameters;
import org.springframework.stereotype.Component;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static healthcare.Authorization.*;

// GET entries in the temporary Bundle dispatcher. Remove with that dispatcher in phase 5.
@Component
class BundleReads {
    private final Storage storage;
    private final ISearchParamRegistry registry;
    private final AuthorizedPages pages;

    BundleReads(Storage storage, ISearchParamRegistry registry, AuthorizedPages pages) {
        this.storage = storage;
        this.registry = registry;
        this.pages = pages;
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
            return page(auth, url, query, type, id, history);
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
        return new Result(200, current, null, WriteChecks.etag(current));
    }

    private Result page(Authorization auth, String url, String raw, String type, String id, boolean history) {
        if (raw.length() > 4096) {
            throw new Refused(400);
        }
        var params = UrlUtil.parseQueryString(raw);
        int count = PageQuery.validate(registry, type, history, params);
        var filters = new SearchParameterMap();
        if (!history) {
            var criteria = new HashMap<String, List<String>>();
            params.forEach((key, values) -> {
                switch (key) {
                    case "_count" -> {}
                    case "_include" -> List.of(values).forEach(value -> filters.addInclude(new Include(value)));
                    case "_revinclude" -> List.of(values).forEach(value -> filters.addRevInclude(new Include(value)));
                    default -> criteria.put(key, List.of(values));
                }
            });
            storage.dao(type).translateRawParameters(criteria, filters);
        }
        var query = new PageQuery(type, id, history, count, filters);
        try {
            PageQuery.authorize(auth, type, id, history);
            var page = pages.firstPage(auth, query, query.execute(storage));
            var kind = history ? BundleTypeEnum.HISTORY : BundleTypeEnum.SEARCHSET;
            var links = new BundleLinks("/fhir", Set.of(), false, kind).setSelf("/fhir" + url);
            if (page.getNextPageId() != null) {
                var request = new SystemRequestDetails();
                request.setFhirServerBase("/fhir");
                request.setParameters(Map.of());
                links.setNext(RestfulServerUtils.createPagingLink(links, request, page.getUuid(), page.getNextPageId(), Map.of()));
            }
            var factory = storage.fhir.newBundleFactory();
            factory.addRootPropertiesToBundle(page.getUuid(), links, null, page.getPublished());
            factory.addResourcesToBundle(page.getResourceListComplete(), kind, "/fhir",
                    BundleInclusionRule.BASED_ON_INCLUDES, Set.of());
            return new Result(200, storage.encode(factory.getResourceBundle()));
        } finally {
            auth.scope = null;
        }
    }
}
