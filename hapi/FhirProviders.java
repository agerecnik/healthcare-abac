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
import org.hl7.fhir.instance.model.api.IBaseBundle;
import org.hl7.fhir.r4.model.Binary;
import org.hl7.fhir.r4.model.Bundle;
import org.hl7.fhir.r4.model.Bundle.BundleEntryComponent;
import org.hl7.fhir.r4.model.Resource;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.Arrays;
import java.util.HashSet;

import static ca.uhn.fhir.interceptor.api.Pointcut.*;
import static healthcare.Authorization.*;
import static org.hl7.fhir.r4.model.Bundle.BundleType.*;
import static org.hl7.fhir.r4.model.Bundle.HTTPVerb.*;

@Component
public class FhirProviders {
    private static final String TYPE = "[A-Z][A-Za-z0-9]*";
    private static final String INSTANCE = TYPE + "/[A-Za-z0-9.-]{1,64}";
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

    @Transaction
    public Bundle transaction(RequestDetails request, @TransactionParam Bundle bundle) {
        var entries = bundle.getEntry();
        boolean batch = bundle.getType() == BATCH;
        if (!batch && bundle.getType() != TRANSACTION) {
            throw new Refused(400);
        }
        if (entries.isEmpty() || entries.size() > 50
                || entries.stream().anyMatch(entry -> !entry.getRequest().hasMethod())) {
            throw new Refused(400);
        }
        var auth = Interaction.active(request).auth;
        auth.require("bundle", json.createObjectNode().put("bundleType", bundle.getType().toCode()));
        var state = new BundleState(request);
        if (!batch) {
            var writes = transactionWrites(bundle, auth);
            if (writes.hasEntry() && writes.getEntry().size() < entries.size()) {
                return executeMixedTransaction((ServletRequestDetails) request, state, bundle, writes);
            }
        }
        var dao = storage.getObject().daos.<Bundle, Object>getSystemDao();
        return verifyBundleResponse(state, bundle, dao.transaction(request, bundle));
    }

    private static Bundle transactionWrites(Bundle bundle, Authorization auth) {
        var writes = new Bundle().setType(TRANSACTION);
        var pending = json.createArrayNode();
        var fullUrls = new HashSet<String>();
        for (var entry : bundle.getEntry()) {
            var entryRequest = entry.getRequest();
            if (!entryRequest.hasUrl() || entry.hasFullUrl() && !fullUrls.add(entry.getFullUrl())) {
                throw new Refused(400);
            }
            if (entryRequest.getMethod() != GET) {
                writes.addEntry(entry);
                pending.addObject().put("type", entryRequest.getUrl().split("/", 2)[0])
                        .put("method", entryRequest.getMethod().toCode());
            }
        }
        // Attribute callbacks can only see committed facts.
        auth.pendingTypes = pending;
        return writes;
    }

    private Bundle executeMixedTransaction(ServletRequestDetails request, BundleState state,
                                           Bundle input, Bundle writes) {
        // HAPI 8.12 runs transaction GETs after commit and reports failures as entry statuses.
        // Invoke its read bindings inside the write transaction so a failed GET rolls everything back.
        return new TransactionTemplate(transactions.getObject()).execute(status -> {
            var dao = storage.getObject().daos.<Bundle, Object>getSystemDao();
            var result = dao.transactionNested(request, writes);
            var entries = input.getEntry();
            for (int i = 0; i < entries.size(); i++) {
                var entry = entries.get(i);
                if (entry.getRequest().getMethod() == GET) {
                    result.getEntry().add(i, readInTransaction(request, entry));
                }
            }
            return verifyBundleResponse(state, input, result);
        });
    }

    private Bundle verifyBundleResponse(BundleState state, Bundle input, Bundle output) {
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
                int status = Refused.safeStatus(Integer.parseInt(response.getStatus().split(" ")[0]));
                if (input.getType() != BATCH) {
                    throw new Refused(status);
                }
                result.setResource(null);
                result.setResponse(new Bundle.BundleEntryResponseComponent().setStatus(Integer.toString(status)));
                continue;
            }
            var interaction = state.interaction(entries.get(i));
            if (entries.get(i).getRequest().getMethod() == GET) {
                interaction.verifyRead(storage.getObject(), result.getResource());
            } else if (interaction.etag != null) {
                // HAPI 8.12 emits a bare version number. Preserve reusable weak If-Match values.
                response.setEtag(interaction.etag);
            }
        }
        state.response = output;
        return output;
    }

    private BundleEntryComponent readInTransaction(ServletRequestDetails request, BundleEntryComponent entry) {
        prepareEntry(BundleState.of(request), entry);
        var readRequest = ServletRequestUtil.getServletSubRequestDetails(
                request, entry.getRequest().getUrl(), "GET", ArrayListMultimap.create());
        var server = request.getServer();
        var method = server.determineResourceMethod(readRequest, readRequest.getRequestPath());
        if (!(method instanceof BaseResourceReturningMethodBinding binding)) {
            throw new Refused(403);
        }
        readRequest.setRestOperationType(binding.getRestOperationType(readRequest));
        var resource = (Resource) binding.doInvokeServer(server, readRequest);
        var result = new BundleEntryComponent().setResource(resource);
        result.getResponse().setStatus("200 OK");
        return result;
    }

    @Hook(STORAGE_TRANSACTION_PROCESSING)
    public void prepareTransaction(RequestDetails request, IBaseBundle input) {
        var bundle = (Bundle) input;
        if (bundle.getType() == BATCH) {
            return; // HAPI invokes this hook again for each independent subtransaction.
        }
        var state = BundleState.of(request);
        state.beginTransaction(bundle);
        var targets = new HashSet<String>();
        for (var entry : bundle.getEntry()) {
            var method = entry.getRequest().getMethod();
            if (method != POST && method != GET && !targets.add(entry.getRequest().getUrl())) {
                throw new Refused(400);
            }
            prepareEntry(state, entry);
        }
    }

    private static void validateReadUrl(String url) {
        String[] parts = url.split("\\?", 2);
        String path = parts[0];
        boolean collection = path.matches(TYPE) || path.equals("_history")
                || path.matches(TYPE + "/_history") || path.matches(INSTANCE + "/_history");
        if (!collection && !path.matches(INSTANCE + "(?:/_history/[0-9]+|/\\$meta)?")) {
            throw new Refused(400);
        }
        if (parts.length == 2) {
            String query = parts[1];
            if (!collection || query.length() > FhirRequestFilter.MAX_QUERY_LENGTH || query.contains("?")
                    || Arrays.stream(query.split("&")).anyMatch(pair -> !pair.contains("="))) {
                throw new Refused(400);
            }
        }
    }

    private void prepareEntry(BundleState state, BundleEntryComponent entry) {
        var entryRequest = entry.getRequest();
        String url = entryRequest.getUrl();
        var resource = entry.getResource();
        if (!entryRequest.hasUrl() || entryRequest.hasIfNoneExist() || entryRequest.hasIfNoneMatch()
                || entryRequest.hasIfModifiedSince() || entryRequest.hasExtension() || resource instanceof Bundle
                || entry.hasFullUrl() && !entry.getFullUrl().matches("urn:uuid:[a-fA-F0-9-]{36}")) {
            throw new Refused(400);
        }
        var interaction = state.prepare(entry);
        if (entryRequest.getMethod() == GET) {
            if (resource != null) {
                throw new Refused(400);
            }
            validateReadUrl(url);
            return;
        }
        if (entryRequest.getMethod() == POST) {
            if (!url.matches(TYPE) || resource == null || !url.equals(resource.fhirType())) {
                throw new Refused(400);
            }
            return;
        }
        prepareInstanceWrite(entry, interaction);
    }

    private void prepareInstanceWrite(BundleEntryComponent entry, Interaction interaction) {
        var entryRequest = entry.getRequest();
        String url = entryRequest.getUrl();
        var resource = entry.getResource();
        if (!url.matches(INSTANCE)) {
            throw new Refused(400);
        }
        String[] parts = url.split("/");
        String type = parts[0];
        String id = parts[1];
        switch (entryRequest.getMethod()) {
            case PUT -> {
                if (resource == null || !resource.fhirType().equals(type)
                        || resource.hasId() && !id.equals(resource.getIdElement().getIdPart())) {
                    throw new Refused(400);
                }
            }
            case PATCH -> {
                if (!(resource instanceof Binary binary) || !FhirRequestFilter.JSON_PATCH.equals(binary.getContentType())) {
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
        interaction.current = storage.getObject().existing(type, id);
        // Check the client's original precondition after authorization, just like direct writes.
        entryRequest.setIfMatch(WriteChecks.etag(interaction.current));
    }
}
