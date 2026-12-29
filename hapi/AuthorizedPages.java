package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.model.api.Include;
import ca.uhn.fhir.model.api.ResourceMetadataKeyEnum;
import ca.uhn.fhir.model.valueset.BundleEntrySearchModeEnum;
import ca.uhn.fhir.rest.api.server.IBundleProvider;
import ca.uhn.fhir.rest.api.server.IRestfulServer;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.api.server.SystemRequestDetails;
import ca.uhn.fhir.rest.server.BundleProviderWithNamedPages;
import ca.uhn.fhir.rest.server.IPagingProvider;
import ca.uhn.fhir.rest.server.IResourceProvider;
import ca.uhn.fhir.rest.server.method.BaseMethodBinding;
import ca.uhn.fhir.rest.server.method.HistoryMethodBinding;
import ca.uhn.fhir.rest.server.method.SearchMethodBinding;
import ca.uhn.fhir.rest.server.util.ISearchParamRegistry;
import com.google.common.cache.Cache;
import com.google.common.cache.CacheBuilder;
import com.google.common.hash.HashCode;
import com.google.common.hash.Hashing;
import jakarta.servlet.http.HttpServletRequest;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Bundle;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

import static ca.uhn.fhir.interceptor.api.Pointcut.*;
import static ca.uhn.fhir.rest.api.RestOperationTypeEnum.*;
import static healthcare.Authorization.*;
import static healthcare.PageQuery.*;

@Component
public class AuthorizedPages {
    private final ObjectProvider<Storage> storage;
    private final ObjectProvider<ISearchParamRegistry> registry;

    private record Cursor(String searchId, HashCode caller, PageQuery query, Set<String> seen) {}
    private final Cache<String, Cursor> cursors = CacheBuilder.newBuilder()
            .maximumSize(500).expireAfterWrite(120, TimeUnit.SECONDS).build();

    AuthorizedPages(ObjectProvider<Storage> storage, ObjectProvider<ISearchParamRegistry> registry) {
        this.storage = storage;
        this.registry = registry;
    }

    static boolean handles(RequestDetails request) {
        var op = request.getRestOperationType();
        return op == SEARCH_TYPE || op == HISTORY_SYSTEM || op == HISTORY_TYPE || op == HISTORY_INSTANCE || op == GET_PAGE;
    }

    static void start(RequestDetails request, HttpServletRequest http, Authorization auth) {
        String path = http.getRequestURI();
        boolean get = http.getMethod().equals("GET");
        String type = request.getResourceName();
        var op = request.getRestOperationType();
        if (op == GET_PAGE) {
            var params = request.getParameters();
            var keys = new HashSet<>(params.keySet());
            keys.remove("_pretty");
            if (!get || !(path.equals("/fhir") || path.equals("/fhir/"))
                    || !keys.equals(Set.of("_getpages", "_pageId", "_bundletype"))
                    || params.values().stream().anyMatch(values -> values.length != 1)
                    || params.containsKey("_pretty") && !"true".equals(params.get("_pretty")[0])) {
                throw new Refused(403);
            }
        } else if (op == SEARCH_TYPE) {
            if (!(get && path.equals("/fhir/" + type)
                    || http.getMethod().equals("POST") && path.equals("/fhir/" + type + "/_search"))) {
                throw new Refused(403);
            }
        } else {
            String scope = op == HISTORY_SYSTEM ? "" : "/" + type;
            if (op == HISTORY_INSTANCE) {
                String id = request.getId().getIdPart();
                if (!id.matches("[A-Za-z0-9.-]{1,64}")) {
                    throw new Refused(403);
                }
                scope += "/" + id;
            }
            if (!get || !path.equals("/fhir" + scope + "/_history")) {
                throw new Refused(403);
            }
        }
        request.getUserData().put(Authorization.class, auth);
    }

    @Hook(SERVER_PROVIDER_METHOD_BOUND)
    public BaseMethodBinding bind(BaseMethodBinding binding) {
        if (binding instanceof SearchMethodBinding && binding.getProvider() instanceof IResourceProvider provider) {
            var type = provider.getResourceType();
            return new SearchMethodBinding(type, type, binding.getMethod(), binding.getContext(), provider) {
                @Override
                public IBundleProvider invokeServer(IRestfulServer<?> server, RequestDetails request, Object[] args) {
                    return first(request, () -> super.invokeServer(server, request, args));
                }

                @Override
                public Set<Include> getRequestIncludesFromParams(Object[] args) {
                    // Includes are part of the stored query, not editable paging parameters.
                    return Set.of();
                }
            };
        }
        if (binding instanceof HistoryMethodBinding) {
            return new HistoryMethodBinding(binding.getMethod(), binding.getContext(), binding.getProvider()) {
                @Override
                protected boolean isOffsetModeHistory() {
                    // Offset links would expose gaps left by unreadable versions.
                    return false;
                }

                @Override
                public IBundleProvider invokeServer(IRestfulServer<?> server, RequestDetails request, Object[] args) {
                    return first(request, () -> super.invokeServer(server, request, args));
                }
            };
        }
        return binding;
    }

    @Hook(STORAGE_PRESEARCH_REGISTERED)
    public void search(RequestDetails request, SearchParameterMap filters) {
        if (request.getRestOperationType() == SEARCH_TYPE) {
            request.getUserData().put(SearchParameterMap.class, filters.clone());
            PageQuery.matches(filters);
        }
    }

    private IBundleProvider first(RequestDetails request, Supplier<IBundleProvider> invoke) {
        var auth = (Authorization) request.getUserData().get(Authorization.class);
        String type = request.getResourceName();
        String id = request.getId() == null ? null : request.getId().getIdPart();
        boolean history = request.getRestOperationType() != SEARCH_TYPE;
        int count = validate(registry.getObject(), type, history, request.getParameters());
        authorize(auth, type, id, history);
        var source = invoke.get();
        var filters = (SearchParameterMap) request.getUserData().get(SearchParameterMap.class);
        if (!history && filters == null) {
            throw new Refused(503);
        }
        var query = new PageQuery(type, id, history, count, filters);
        return checked(request, firstPage(auth, query, source));
    }

    IBundleProvider firstPage(Authorization auth, PageQuery query, IBundleProvider source) {
        return select(auth, new Cursor(uuid(), caller(auth), query, Set.of()), uuid(), source);
    }

    private IBundleProvider select(Authorization auth, Cursor cursor, String pageId, IBundleProvider source) {
        var query = cursor.query;
        var rows = source.getResources(0, MAX_CANDIDATES + 1);
        if (rows.size() > MAX_CANDIDATES) {
            throw new Refused(503);
        }
        var seen = new HashSet<>(cursor.seen);
        var selected = new ArrayList<IBaseResource>();
        var store = storage.getObject();
        String next = null;
        for (var row : rows) {
            var id = row.getIdElement();
            String key = (query.history() ? id.toUnqualified() : id.toUnqualifiedVersionless()).getValue();
            if (seen.contains(key) || ResourceMetadataKeyEnum.DELETED_AT.get(row) != null) {
                continue;
            }
            if (query.history()) {
                var current = store.read(row.fhirType(), id.getIdPart());
                if (current == null || !auth.allowed("read", target(current), json.createObjectNode())) {
                    continue;
                }
            }
            if (!auth.allowed("read", target(store.encode(row)), json.createObjectNode())) {
                continue;
            }
            if (selected.size() == query.count()) {
                // Look ahead by one authorized match. The next request must check it again.
                if (seen.size() >= MAX_CANDIDATES) {
                    throw new Refused(503);
                }
                next = uuid();
                break;
            }
            seen.add(key);
            selected.add(row);
        }
        if (!query.history() && !selected.isEmpty()
                && (query.filters().hasIncludes() || query.filters().hasRevIncludes())) {
            include(auth, store, query, selected);
        }
        if (next != null) {
            cursors.put(next, new Cursor(cursor.searchId, cursor.caller, query, Set.copyOf(seen)));
        }
        return new BundleProviderWithNamedPages(selected, cursor.searchId, pageId, null).setNextPageId(next);
    }

    private void include(Authorization auth, Storage store, PageQuery query, List<IBaseResource> selected) {
        var ids = selected.stream().map(row -> row.getIdElement().getIdPart()).toList();
        var dao = store.dao(query.type());
        var params = new SearchParameterMap().setLoadSynchronousUpTo(MAX_CANDIDATES + 1);
        dao.translateRawParameters(Map.of("_id", List.of(String.join(",", ids))), params);
        params.setIncludes(query.filters().getIncludes());
        params.setRevIncludes(query.filters().getRevIncludes());
        var rows = dao.search(params, new SystemRequestDetails()).getResources(0, MAX_CANDIDATES + 1);
        if (rows.size() > MAX_CANDIDATES) {
            throw new Refused(503);
        }
        for (var row : rows) {
            if (ResourceMetadataKeyEnum.ENTRY_SEARCH_MODE.get(row) == BundleEntrySearchModeEnum.INCLUDE
                    && auth.allowed("read", target(store.encode(row)), json.createObjectNode())) {
                selected.add(row);
            }
        }
    }

    private static IBundleProvider checked(RequestDetails request, IBundleProvider page) {
        request.getUserData().put(IBundleProvider.class, page);
        return page;
    }

    static void verify(RequestDetails request, IBaseResource response) {
        var page = (IBundleProvider) request.getUserData().get(IBundleProvider.class);
        if (page == null || !(response instanceof Bundle bundle) || bundle.hasTotal()
                || !bundle.getEntry().stream().map(Bundle.BundleEntryComponent::getResource).toList()
                        .equals(page.getResourceListComplete())) {
            throw new Refused(403);
        }
    }

    private static HashCode caller(Authorization auth) {
        return Hashing.sha256().hashString(auth.token, StandardCharsets.UTF_8);
    }

    private static String uuid() {
        return UUID.randomUUID().toString();
    }

    // Only the REST server uses these continuations. Keep the starter's internal paging bean intact.
    final IPagingProvider paging = new IPagingProvider() {
        @Override
        public IBundleProvider retrieveResultList(RequestDetails request, String searchId, String pageId) {
            var auth = (Authorization) request.getUserData().get(Authorization.class);
            var cursor = cursors.getIfPresent(pageId);
            if (cursor == null || !cursor.searchId.equals(searchId) || !cursor.caller.equals(caller(auth))
                    || !(cursor.query.history() ? "history" : "searchset").equals(request.getParameters().get("_bundletype")[0])) {
                throw new Refused(403);
            }
            var query = cursor.query;
            authorize(auth, query.type(), query.id(), query.history());
            var source = query.execute(storage.getObject());
            return checked(request, select(auth, cursor, pageId, source));
        }

        @Override
        public IBundleProvider retrieveResultList(RequestDetails request, String searchId) {
            throw new Refused(403);
        }

        @Override
        public String storeResultList(RequestDetails request, IBundleProvider list) {
            return list.getUuid();
        }

        @Override
        public int getDefaultPageSize() {
            return DEFAULT_COUNT;
        }

        @Override
        public int getMaximumPageSize() {
            return MAX_COUNT;
        }
    };
}
