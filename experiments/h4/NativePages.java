package healthcare;

import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.rest.api.server.IBundleProvider;
import ca.uhn.fhir.rest.api.server.IRestfulServer;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.api.server.SystemRequestDetails;
import ca.uhn.fhir.rest.server.BundleProviderWithNamedPages;
import ca.uhn.fhir.rest.server.IPagingProvider;
import ca.uhn.fhir.rest.server.IResourceProvider;
import ca.uhn.fhir.rest.server.method.SearchMethodBinding;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.springframework.beans.factory.ObjectProvider;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.Set;
import java.util.UUID;

import static healthcare.Authorization.*;
import static healthcare.Probe.failure;

final class NativePages implements IPagingProvider {
    private final ObjectProvider<Storage> storage;

    // One outstanding continuation is enough for the serial experiment.
    private record Cursor(String id, String page, String token, String type, SearchParameterMap query,
                          Set<String> seen) {}
    private volatile Cursor cursor;

    NativePages(ObjectProvider<Storage> storage) {
        this.storage = storage;
    }

    SearchMethodBinding wrap(SearchMethodBinding original, IResourceProvider provider) {
        var type = provider.getResourceType();
        return new SearchMethodBinding(type, type, original.getMethod(), original.getContext(), provider) {
            @Override
            public IBundleProvider invokeServer(IRestfulServer<?> server, RequestDetails request, Object[] args) {
                var probe = Probe.of(request);
                String name = request.getResourceName();
                authorize(probe, name);
                var source = super.invokeServer(server, request, args);
                var first = new Cursor(uuid(), uuid(), probe.auth.token, name, probe.query, Set.of());
                return page(probe, source, first);
            }
        };
    }

    private static void authorize(Probe probe, String type) {
        probe.auth.scope = uuid();
        probe.require("search", json.createObjectNode().put("resourceType", type));
    }

    private IBundleProvider page(Probe probe, IBundleProvider source, Cursor current) {
        probe.mark("page");
        var rows = source.getResources(0, 501);
        if (rows.size() > 500 || current.query == null) {
            throw failure(503);
        }
        int limit = current.query.getCount() == null ? getDefaultPageSize() : current.query.getCount();
        var seen = new HashSet<>(current.seen);
        var visible = new ArrayList<IBaseResource>();
        String next = null;
        for (var row : rows) {
            String id = row.getIdElement().getIdPart();
            if (seen.contains(id) || !probe.allowed("read", target(storage.getObject().encode(row)),
                    json.createObjectNode())) {
                continue;
            }
            if (visible.size() == limit) {
                next = uuid();
                cursor = new Cursor(current.id, next, current.token, current.type, current.query, Set.copyOf(seen));
                break;
            }
            visible.add(row);
            seen.add(id);
        }
        return new BundleProviderWithNamedPages(visible, current.id, current.page, null).setNextPageId(next);
    }

    @Override
    public IBundleProvider retrieveResultList(RequestDetails request, String id, String page) {
        var probe = Probe.of(request);
        probe.mark("retrieve");
        var next = cursor;
        if (next == null || !next.id.equals(id) || !next.page.equals(page)
                || !next.token.equals(probe.auth.token)) {
            throw failure(403);
        }
        authorize(probe, next.type);
        var query = next.query.clone().setCount(501).setLoadSynchronousUpTo(501);
        var source = storage.getObject().dao(next.type).search(query, new SystemRequestDetails());
        return page(probe, source, next);
    }

    public IBundleProvider retrieveResultList(RequestDetails request, String id) {
        throw failure(403);
    }

    public String storeResultList(RequestDetails request, IBundleProvider list) {
        return list.getUuid();
    }

    private static String uuid() {
        return UUID.randomUUID().toString();
    }

    public int getDefaultPageSize() {
        return 20;
    }

    public int getMaximumPageSize() {
        return 100;
    }
}
