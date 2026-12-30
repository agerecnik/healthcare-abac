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
        if (!batch && bundle.getType() != TRANSACTION || entries.isEmpty() || entries.size() > 50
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
            var op = entry.getRequest();
            if (!op.hasUrl() || entry.hasFullUrl() && !fullUrls.add(entry.getFullUrl())) {
                throw new Refused(400);
            }
            if (op.getMethod() != GET) {
                writes.addEntry(entry);
                pending.addObject().put("type", op.getUrl().split("/", 2)[0]).put("method", op.getMethod().toCode());
            }
        }
        // Attribute callbacks can only see committed facts.
        auth.pendingTypes = pending;
        return writes;
    }

    private Bundle executeMixedTransaction(ServletRequestDetails request, BundleState state,
                                           Bundle input, Bundle writes) {
        // Native transaction GETs run after commit and turn read failures into entry statuses.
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
    public void prepareTransaction(RequestDetails request, IBaseBundle input) {
        var bundle = (Bundle) input;
        if (bundle.getType() == BATCH) {
            return; // HAPI invokes this hook again for each independent subtransaction.
        }
        var state = BundleState.of(request);
        state.beginTransaction(bundle);
        var targets = new HashSet<String>();
        for (var entry : bundle.getEntry()) {
            var op = entry.getRequest();
            if (op.getMethod() != POST && op.getMethod() != GET && !targets.add(op.getUrl())) {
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
            if (!collection || query.length() > 4096 || query.contains("?")
                    || Arrays.stream(query.split("&")).anyMatch(pair -> !pair.contains("="))) {
                throw new Refused(400);
            }
        }
    }

    private void prepareEntry(BundleState state, BundleEntryComponent entry) {
        var op = entry.getRequest();
        String url = op.getUrl();
        var resource = entry.getResource();
        if (!op.hasUrl() || op.hasIfNoneExist() || op.hasIfNoneMatch() || op.hasIfModifiedSince()
                || op.hasExtension() || resource instanceof Bundle
                || entry.hasFullUrl() && !entry.getFullUrl().matches("urn:uuid:[a-fA-F0-9-]{36}")) {
            throw new Refused(400);
        }
        var interaction = state.prepare(entry);
        if (op.getMethod() == GET) {
            if (resource != null) {
                throw new Refused(400);
            }
            validateReadUrl(url);
            return;
        }
        if (op.getMethod() == POST) {
            if (!url.matches(TYPE) || resource == null || !url.equals(resource.fhirType())) {
                throw new Refused(400);
            }
            return;
        }
        if (!url.matches(INSTANCE)) {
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
        interaction.current = storage.getObject().existing(parts[0], parts[1]);
        // Check the client's original precondition after authorization, just like direct writes.
        op.setIfMatch(WriteChecks.etag(interaction.current));
    }
}
