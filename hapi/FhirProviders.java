package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.rest.annotation.Transaction;
import ca.uhn.fhir.rest.annotation.TransactionParam;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.server.method.BaseMethodBinding;
import ca.uhn.fhir.rest.server.method.BaseResourceReturningMethodBinding;
import ca.uhn.fhir.rest.server.method.TransactionMethodBinding;
import ca.uhn.fhir.rest.server.servlet.ServletRequestDetails;
import ca.uhn.fhir.rest.server.util.ServletRequestUtil;
import com.google.common.collect.ArrayListMultimap;
import healthcare.FhirAuthorization.Call;
import org.hl7.fhir.instance.model.api.IBaseBundle;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Binary;
import org.hl7.fhir.r4.model.Bundle;
import org.hl7.fhir.r4.model.Bundle.BundleEntryComponent;
import org.hl7.fhir.r4.model.Resource;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;

import static ca.uhn.fhir.interceptor.api.Pointcut.*;
import static healthcare.Authorization.*;
import static org.hl7.fhir.r4.model.Bundle.BundleType.*;
import static org.hl7.fhir.r4.model.Bundle.HTTPVerb.*;

@Component
public class FhirProviders {
    private final AuthorizedPages pages;
    private final ObjectProvider<Storage> storage;
    private final ObjectProvider<PlatformTransactionManager> transactions;

    FhirProviders(AuthorizedPages pages, ObjectProvider<Storage> storage,
                  ObjectProvider<PlatformTransactionManager> transactions) {
        this.pages = pages;
        this.storage = storage;
        this.transactions = transactions;
    }

    @Hook(SERVER_PROVIDER_METHOD_BOUND)
    public BaseMethodBinding bind(BaseMethodBinding binding) throws NoSuchMethodException {
        if (binding instanceof TransactionMethodBinding) {
            var method = FhirProviders.class.getMethod("transaction", RequestDetails.class, Bundle.class);
            return new TransactionMethodBinding(method, binding.getContext(), this);
        }
        return pages.bind(binding);
    }

    // HAPI subrequests share the parent's user data. Keep one authorization record per
    // entry, including repeated URLs in a batch. HAPI runs batch entries serially.
    static class State {
        final Call root;
        final Map<BundleEntryComponent, Call> calls = new IdentityHashMap<>();
        final ArrayDeque<Call> reads = new ArrayDeque<>();
        List<BundleEntryComponent> transactionEntries;
        Bundle response;

        State(Call root) {
            this.root = root;
        }

        Call write(IBaseResource resource, Bundle.HTTPVerb method) {
            for (var entry : transactionEntries) {
                var op = entry.getRequest();
                if (op.getMethod() != method && !(method == PUT && op.getMethod() == PATCH)) {
                    continue;
                }
                // Creates have no assigned ID at prestorage. For PATCH, HAPI supplies the
                // target resource to hooks instead of the request's Binary.
                if (method == POST ? entry.getResource() == resource
                        : op.getUrl().equals(resource.fhirType() + "/" + resource.getIdElement().getIdPart())) {
                    return calls.get(entry);
                }
            }
            throw new Refused(403);
        }
    }

    static State state(RequestDetails request) {
        return (State) request.getUserData().get(State.class);
    }

    @Transaction
    public Bundle transaction(RequestDetails request, @TransactionParam Bundle bundle) {
        var entries = bundle.getEntry();
        boolean batch = bundle.getType() == BATCH;
        if (!batch && bundle.getType() != TRANSACTION || entries.isEmpty() || entries.size() > 50
                || entries.stream().anyMatch(entry -> !entry.getRequest().hasMethod())) {
            throw new Refused(400);
        }
        var state = new State(FhirAuthorization.call(request));
        request.getUserData().put(State.class, state);
        var auth = state.root.auth;
        auth.require("bundle", json.createObjectNode().put("bundleType", bundle.getType().toCode()));
        var dao = storage.getObject().daos.<Bundle, Object>getSystemDao();
        if (!batch) {
            var writes = new Bundle().setType(TRANSACTION);
            var pending = json.createArrayNode();
            var names = new HashSet<String>();
            for (var entry : entries) {
                if (!entry.getRequest().hasUrl() || entry.hasFullUrl() && !names.add(entry.getFullUrl())) {
                    throw new Refused(400);
                }
                var op = entry.getRequest();
                if (op.getMethod() != GET) {
                    writes.addEntry(entry);
                    pending.addObject().put("type", op.getUrl().split("/", 2)[0]).put("method", op.getMethod().toCode());
                }
            }
            // Attribute callbacks can only see committed facts.
            auth.pendingTypes = pending;
            if (writes.hasEntry() && writes.getEntry().size() < entries.size()) {
                // Native transaction GETs run after commit and turn read failures into entry statuses.
                return new TransactionTemplate(transactions.getObject()).execute(status -> {
                    var result = dao.transactionNested(request, writes);
                    for (int i = 0; i < entries.size(); i++) {
                        var entry = entries.get(i);
                        if (entry.getRequest().getMethod() == GET) {
                            result.getEntry().add(i, read((ServletRequestDetails) request, entry));
                        }
                    }
                    return finish(state, bundle, result);
                });
            }
        }
        return finish(state, bundle, dao.transaction(request, bundle));
    }

    private Bundle finish(State state, Bundle input, Bundle output) {
        var entries = input.getEntry();
        if (output.getEntry().size() != entries.size()) {
            throw new Refused(503);
        }
        for (int i = 0; i < entries.size(); i++) {
            var result = output.getEntry().get(i);
            var response = result.getResponse();
            // HAPI's diagnostic outcomes can include stored values.
            response.setOutcome(null);
            if (!response.getStatus().startsWith("2")) {
                int status = Integer.parseInt(response.getStatus().split(" ")[0]);
                if (status == 404 || status == 410) {
                    status = 403;
                }
                if (input.getType() != BATCH) {
                    throw new Refused(status);
                }
                result.setResource(null);
                result.setResponse(new Bundle.BundleEntryResponseComponent().setStatus(Integer.toString(status)));
                continue;
            }
            var call = state.calls.get(entries.get(i));
            if (entries.get(i).getRequest().getMethod() == GET) {
                call.verifyRead(storage.getObject(), result.getResource());
            } else if (call.etag != null) {
                // HAPI 8.12 emits a bare version number. Preserve reusable weak If-Match values.
                response.setEtag(call.etag);
            }
        }
        state.response = output;
        return output;
    }

    private BundleEntryComponent read(ServletRequestDetails request, BundleEntryComponent entry) {
        var state = state(request);
        prepare(state, entry);
        var sub = ServletRequestUtil.getServletSubRequestDetails(
                request, entry.getRequest().getUrl(), "GET", ArrayListMultimap.create());
        var server = request.getServer();
        if (!(server.determineResourceMethod(sub, sub.getRequestPath()) instanceof BaseResourceReturningMethodBinding binding)) {
            throw new Refused(403);
        }
        sub.setRestOperationType(binding.getRestOperationType(sub));
        var resource = (Resource) binding.doInvokeServer(server, sub);
        var result = new BundleEntryComponent().setResource(resource);
        result.getResponse().setStatus("200 OK");
        return result;
    }

    @Hook(STORAGE_TRANSACTION_PROCESSING)
    public void processing(RequestDetails request, IBaseBundle input) {
        var bundle = (Bundle) input;
        if (bundle.getType() == BATCH) {
            return; // HAPI invokes this hook again for each independent subtransaction.
        }
        var state = state(request);
        state.transactionEntries = bundle.getEntry();
        state.reads.clear();
        var targets = new HashSet<String>();
        for (var entry : state.transactionEntries) {
            var op = entry.getRequest();
            if (op.getMethod() != POST && op.getMethod() != GET && !targets.add(op.getUrl())) {
                throw new Refused(400);
            }
            prepare(state, entry);
        }
    }

    private void prepare(State state, BundleEntryComponent entry) {
        var op = entry.getRequest();
        String url = op.getUrl();
        var resource = entry.getResource();
        if (!op.hasUrl() || op.hasIfNoneExist() || op.hasIfNoneMatch() || op.hasIfModifiedSince()
                || op.hasExtension() || resource instanceof Bundle
                || entry.hasFullUrl() && !entry.getFullUrl().matches("urn:uuid:[a-fA-F0-9-]{36}")) {
            throw new Refused(400);
        }
        var call = new Call(state.root.auth, op.getIfMatch(), state.root.representation);
        state.calls.put(entry, call);
        if (op.getMethod() == GET) {
            String[] parts = url.split("\\?", 2);
            String path = parts[0];
            if (resource != null || !path.matches("_history|[A-Z][A-Za-z0-9]*(?:/_history|/[A-Za-z0-9.-]{1,64}(?:/(_history(/[0-9]+)?|\\$meta))?)?")
                    || parts.length == 2 && (parts[1].length() > 4096 || parts[1].contains("?")
                        || Arrays.stream(parts[1].split("&")).anyMatch(pair -> !pair.contains("="))
                        || path.contains("/") && !path.endsWith("/_history"))) {
                throw new Refused(400);
            }
            state.reads.add(call);
            return;
        }
        if (op.getMethod() == POST) {
            if (!url.matches("[A-Z][A-Za-z0-9]*") || resource == null || !url.equals(resource.fhirType())) {
                throw new Refused(400);
            }
            return;
        }
        if (!url.matches("[A-Z][A-Za-z0-9]*/[A-Za-z0-9.-]{1,64}")) {
            throw new Refused(400);
        }
        String[] parts = url.split("/");
        switch (op.getMethod()) {
            case PUT -> {
                if (resource == null || !resource.fhirType().equals(parts[0])
                        || resource.hasId() && !parts[1].equals(resource.getIdElement().getIdPart())) {
                    throw new Refused(400);
                }
            }
            case PATCH -> {
                if (!(resource instanceof Binary binary) || !"application/json-patch+json".equals(binary.getContentType())) {
                    throw new Refused(415);
                }
            }
            case DELETE -> {
                if (resource != null) {
                    throw new Refused(400);
                }
            }
            default -> throw new Refused(400);
        }
        call.current = storage.getObject().existing(parts[0], parts[1]);
        // Check the client's original precondition after authorization, just like direct writes.
        op.setIfMatch(WriteChecks.etag(call.current));
    }
}
