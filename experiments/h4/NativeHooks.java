package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.interceptor.model.PrePatchDetails;
import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.rest.api.PatchTypeEnum;
import ca.uhn.fhir.rest.api.PreferReturnEnum;
import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import ca.uhn.fhir.rest.api.server.IPreResourceAccessDetails;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.server.IResourceProvider;
import ca.uhn.fhir.rest.server.RestfulServer;
import ca.uhn.fhir.rest.server.method.BaseMethodBinding;
import ca.uhn.fhir.rest.server.method.SearchMethodBinding;
import ca.uhn.fhir.rest.server.method.TransactionMethodBinding;
import jakarta.servlet.http.HttpServletRequest;
import org.hl7.fhir.instance.model.api.IBaseBundle;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Bundle;
import org.hl7.fhir.r4.model.Observation;
import org.hl7.fhir.r4.model.Patient;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Set;

import static ca.uhn.fhir.interceptor.api.Pointcut.*;
import static healthcare.Authorization.*;
import static healthcare.Probe.failure;

@Component
public class NativeHooks {
    private final ObjectProvider<Storage> storage;
    private final MixedTransaction transaction;
    private final NativePages pages;
    private final ObjectProvider<RestfulServer> server;
    private int transactions;
    private int searches;

    NativeHooks(ObjectProvider<Storage> storage, MixedTransaction transaction, ObjectProvider<RestfulServer> server) {
        this.storage = storage;
        this.transaction = transaction;
        this.server = server;
        pages = new NativePages(storage);
    }

    @EventListener(ApplicationReadyEvent.class)
    public void ready() {
        server.getObject().setDefaultPreferReturn(PreferReturnEnum.MINIMAL);
        server.getObject().setPagingProvider(pages);
        System.out.println("H4 " + getClass().getProtectionDomain().getCodeSource().getLocation()
                + " transactions=" + transactions + " searches=" + searches);
    }

    @Hook(SERVER_PROVIDER_METHOD_BOUND)
    public BaseMethodBinding bind(BaseMethodBinding binding) throws NoSuchMethodException {
        if (binding instanceof TransactionMethodBinding) {
            transactions++;
            var method = MixedTransaction.class.getMethod("transaction", RequestDetails.class, Bundle.class);
            return new TransactionMethodBinding(method, binding.getContext(), transaction);
        }
        if (binding instanceof SearchMethodBinding search && binding.getProvider() instanceof IResourceProvider rp) {
            searches++;
            return pages.wrap(search, rp);
        }
        return binding;
    }

    @Hook(SERVER_INCOMING_REQUEST_POST_PROCESSED)
    public boolean incoming(RequestDetails request, HttpServletRequest servlet) {
        var probe = (Probe) servlet.getAttribute(Probe.class.getName());
        if (probe == null || transactions != 1 || searches != 146) {
            throw failure(403);
        }
        request.getUserData().put(Probe.class, probe);
        var operation = request.getRestOperationType();
        probe.mark("route." + operation.name());
        switch (operation) {
            case READ, CREATE, UPDATE, PATCH, TRANSACTION -> {
                if (!request.getParameters().isEmpty() || request.getHeader("If-None-Exist") != null) {
                    throw failure(403);
                }
            }
            case SEARCH_TYPE -> {
                var params = request.getParameters();
                if (!Set.of("_count", "_id").containsAll(params.keySet())
                        || params.values().stream().anyMatch(values -> values.length != 1)
                        || params.containsKey("_count") && !params.get("_count")[0].matches("[1-9][0-9]?|100")) {
                    throw failure(403);
                }
            }
            case GET_PAGE -> {
                var params = request.getParameters();
                if (!Set.of("_getpages", "_pageId", "_pretty", "_bundletype").equals(params.keySet())
                        || params.values().stream().anyMatch(values -> values.length != 1)
                        || !"searchset".equals(params.get("_bundletype")[0])) {
                    throw failure(403);
                }
            }
            default -> throw failure(403);
        }
        return true;
    }

    @Hook(SERVER_INCOMING_REQUEST_PRE_HANDLED)
    public void handling(RequestDetails request, RestOperationTypeEnum type) {
        Probe.of(request).mark("handle." + type.name());
    }

    @Hook(STORAGE_PRESEARCH_REGISTERED)
    public void query(RequestDetails request, SearchParameterMap params) {
        var probe = Probe.of(request);
        probe.mark("query");
        probe.query = params.clone();
        params.setCount(501).setLoadSynchronousUpTo(501);
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_PREPATCH)
    public void patch(RequestDetails request, PrePatchDetails patch) {
        var probe = Probe.of(request);
        probe.mark("prepatch");
        probe.watch();
        if (patch.getPatchType() != PatchTypeEnum.JSON_PATCH) {
            throw failure(403);
        }
        probe.require("read", target(storage.getObject().encode(patch.getResource())));
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_UPDATED)
    public void update(RequestDetails request, IBaseResource old, IBaseResource next) {
        var probe = Probe.of(request);
        probe.mark("preupdate");
        probe.watch();
        var current = storage.getObject().encode(old);
        var proposed = storage.getObject().encode(next);
        String type = old.fhirType();
        if (next instanceof Observation) {
            probe.mark("updating" + reference(next));
        }
        String key = type + "/" + old.getIdElement().getIdPart();
        String match = probe.bundle ? probe.matches.get(key) : request.getHeader("If-Match");
        boolean matched = ("W/\"" + current.at("/meta/versionId").asText() + "\"").equals(match);
        var resource = target(current);
        resource.set("proposedResource", select(proposed, config.path("fields").path(type)));
        var context = json.createObjectNode().put("versionMatched", matched);
        context.set("changedPaths", Changes.between(current, proposed));
        if (!probe.allowed("update", resource, context)) {
            throw failure(403);
        }
        probe.updates.put(key, Changes.effective(proposed));
    }

    // Test fault. Simulate a later interceptor changing the authorized proposal.
    @Hook(value = STORAGE_PRESTORAGE_RESOURCE_UPDATED, order = 1000)
    public void alter(RequestDetails request, IBaseResource old, IBaseResource next) {
        if (next instanceof Patient patient && Files.exists(Path.of("/faults/alter"))) {
            Probe.of(request).mark("alter");
            patient.setActive(!patient.getActive());
        }
    }

    @Hook(STORAGE_PRECOMMIT_RESOURCE_UPDATED)
    public void verify(RequestDetails request, IBaseResource old, IBaseResource next) {
        var probe = Probe.of(request);
        probe.mark("verify");
        String key = old.fhirType() + "/" + old.getIdElement().getIdPart();
        if (!Changes.effective(storage.getObject().encode(next)).equals(probe.updates.remove(key))) {
            throw failure(409);
        }
    }

    private static String reference(IBaseResource resource) {
        if (resource instanceof Observation observation) {
            String ref = observation.getSubject().getReference();
            if (ref != null && ref.startsWith("urn:uuid:")) {
                return ".urn";
            }
            if (ref != null && ref.startsWith("Patient/")) {
                return ".resolved";
            }
            return ".other";
        }
        return "." + resource.fhirType();
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_CREATED)
    public void creating(RequestDetails request, IBaseResource resource) {
        var probe = Probe.of(request);
        probe.mark("creating" + reference(resource));
        probe.watch();
        if (!probe.bundle && request.getRestOperationType() != RestOperationTypeEnum.CREATE) {
            throw failure(403);
        }
    }

    @Hook(STORAGE_PRECOMMIT_RESOURCE_CREATED)
    public void created(RequestDetails request, IBaseResource resource) {
        var probe = Probe.of(request);
        probe.mark("created" + reference(resource));
        var target = json.createObjectNode().put("resourceType", resource.fhirType());
        target.set("proposedResource", select(storage.getObject().encode(resource),
                config.path("fields").path(resource.fhirType())));
        probe.require("create", target);
    }

    @Hook(STORAGE_PREACCESS_RESOURCES)
    public void access(RequestDetails request, IPreResourceAccessDetails details) {
        var probe = Probe.of(request);
        probe.mark("access." + request.getRestOperationType());
        for (int i = 0; i < details.size(); i++) {
            // In 8.12.0 a plain GET inside a native batch can be classified as VREAD.
            if (request.getRestOperationType() == RestOperationTypeEnum.READ
                    || request.getRestOperationType() == RestOperationTypeEnum.VREAD) {
                probe.require("read", target(storage.getObject().encode(details.getResource(i))));
            } else if (probe.representation && !probe.bundle && !disclose(probe, details.getResource(i))) {
                details.setDontReturnResourceAtIndex(i);
            }
        }
    }

    private boolean disclose(Probe probe, IBaseResource resource) {
        probe.mark("representation");
        return probe.allowed("read", target(storage.getObject().encode(resource)), json.createObjectNode());
    }

    @Hook(STORAGE_PRESHOW_RESOURCES)
    public void show(RequestDetails request) {
        Probe.of(request).mark("show");
    }

    @Hook(STORAGE_TRANSACTION_PROCESSING)
    public void processing(RequestDetails request) {
        Probe.of(request).mark("processing");
    }

    @Hook(STORAGE_TRANSACTION_PROCESSED)
    public void processed(RequestDetails request, IBaseBundle response) {
        var probe = Probe.of(request);
        probe.mark("processed");
        for (var entry : ((Bundle) response).getEntry()) {
            if (entry.hasResource() && (!probe.representation || !disclose(probe, entry.getResource()))) {
                entry.setResource(null);
            }
        }
    }

    @Hook(STORAGE_TRANSACTION_RESPONSE_ASSEMBLED)
    public void assembled(RequestDetails request) {
        Probe.of(request).mark("assembled");
    }

    @Hook(STORAGE_TRANSACTION_RESPONSE_FINALIZED)
    public void finalized(RequestDetails request) {
        Probe.of(request).mark("finalized");
    }

    @Hook(SERVER_OUTGOING_RESPONSE)
    public boolean outgoing(RequestDetails request) {
        Probe.of(request).mark("outgoing");
        return true;
    }
}
