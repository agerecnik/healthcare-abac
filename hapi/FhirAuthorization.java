package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.interceptor.model.PrePatchDetails;
import ca.uhn.fhir.rest.api.PatchTypeEnum;
import ca.uhn.fhir.rest.api.RequestTypeEnum;
import ca.uhn.fhir.rest.api.server.IBundleProvider;
import ca.uhn.fhir.rest.api.server.IPreResourceAccessDetails;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.api.server.ResponseDetails;
import ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException;
import com.fasterxml.jackson.core.JsonToken;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import org.hl7.fhir.instance.model.api.IBaseBundle;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Bundle;
import org.hl7.fhir.r4.model.Bundle.HTTPVerb;
import org.springframework.http.MediaType;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.io.IOException;
import java.util.List;

import static ca.uhn.fhir.interceptor.api.Pointcut.*;
import static ca.uhn.fhir.rest.api.RestOperationTypeEnum.*;
import static healthcare.Authorization.*;

public class FhirAuthorization {
    private static final MediaType FHIR_JSON = MediaType.valueOf("application/fhir+json");
    private final Storage storage;
    private final WriteChecks checks;

    FhirAuthorization(Storage storage, WriteChecks checks) {
        this.storage = storage;
        this.checks = checks;
    }

    static class Call {
        final Authorization auth;
        final String ifMatch;
        final boolean representation;
        ObjectNode current;
        ObjectNode response;
        String etag;
        WriteChecks.Expected change;
        IBundleProvider page;
        boolean meta;
        boolean patched;

        Call(Authorization auth, String ifMatch, boolean representation) {
            this.auth = auth;
            this.ifMatch = ifMatch;
            this.representation = representation;
        }

        void verifyRead(Storage storage, IBaseResource resource) {
            if (page != null) {
                AuthorizedPages.verify(page, resource);
                return;
            }
            if (resource == null || (meta ? !"Parameters".equals(resource.fhirType())
                    : !storage.encode(resource).equals(response))) {
                throw new Refused(403);
            }
        }
    }

    static Call call(RequestDetails request) {
        if (request.getUserData().get(Call.class) instanceof Call call) {
            return call;
        }
        throw new Refused(403);
    }

    @Hook(SERVER_INCOMING_REQUEST_POST_PROCESSED)
    public boolean incoming(RequestDetails request, HttpServletRequest http) throws IOException {
        var auth = (Authorization) http.getAttribute(Authorization.class.getName());
        if (auth == null) {
            throw new Refused(403);
        }
        requireJson(request);
        if (AuthorizedPages.handles(request)) {
            request.getUserData().put(Call.class, new Call(auth, null, false));
            AuthorizedPages.checkRoute(request, http);
            return true;
        }
        var prefer = request.getHeaders("Prefer");
        if (!prefer.isEmpty() && !prefer.equals(List.of("return=minimal"))
                && !prefer.equals(List.of("return=representation"))) {
            throw new Refused(400);
        }
        var call = new Call(auth, request.getHeader("If-Match"), prefer.contains("return=representation"));
        request.getUserData().put(Call.class, call);
        var operation = request.getRestOperationType();
        if (operation == TRANSACTION) {
            if (!List.of("/fhir", "/fhir/").contains(http.getRequestURI()) || call.ifMatch != null
                    || !request.getParameters().isEmpty()) {
                throw new Refused(403);
            }
            request.setRequestContents(readBody(http, false));
            return true;
        }
        checkRoute(request, http);
        if (operation == CREATE || operation == UPDATE || operation == PATCH) {
            request.setRequestContents(readBody(http, operation == PATCH));
        }
        if (operation == UPDATE || operation == PATCH || operation == DELETE) {
            call.current = storage.existing(request.getResourceName(), request.getId().getIdPart());
            if (operation != DELETE) {
                request.setHeaders("If-Match", List.of(WriteChecks.etag(call.current)));
            }
        }
        return true;
    }

    @Hook(SERVER_INCOMING_REQUEST_PRE_HANDLED)
    public void read(RequestDetails request) {
        if (request.getRequestType() != RequestTypeEnum.GET) {
            return;
        }
        var bundle = FhirProviders.state(request);
        if (bundle != null) {
            var entry = bundle.reads.remove();
            request.getUserData().put(Call.class, entry);
            // HAPI 8.12 uses the binding's default VREAD for ordinary GETs in a batch.
            if (request.getRestOperationType() == VREAD && !request.getId().hasVersionIdPart()) {
                request.setRestOperationType(READ);
            }
        }
        if (AuthorizedPages.handles(request)) {
            return;
        }
        var call = call(request);
        call.auth.scope = null;
        if (request.getRestOperationType() == READ) {
            return;
        }
        var current = storage.existing(request.getResourceName(), request.getId().getIdPart());
        switch (request.getRestOperationType()) {
            case VREAD -> {
                call.auth.require("history", target(current));
                call.auth.require("read", target(current));
            }
            case META, EXTENDED_OPERATION_INSTANCE -> {
                call.auth.require("meta", target(current));
                call.meta = true;
            }
            default -> throw new Refused(403);
        }
    }

    private static void checkRoute(RequestDetails request, HttpServletRequest http) {
        var operation = request.getRestOperationType();
        String type = request.getResourceName();
        if (operation == null || type == null || http.getQueryString() != null || !request.getParameters().isEmpty()) {
            throw new Refused(403);
        }
        String id = request.getId() == null ? null : request.getId().getIdPart();
        if (operation != CREATE && (id == null || !id.matches("[A-Za-z0-9.-]{1,64}"))) {
            throw new Refused(403);
        }
        String instance = type + "/" + id;
        String route = switch (operation) {
            case CREATE -> type;
            case READ, UPDATE, PATCH, DELETE -> instance;
            case VREAD -> {
                if (!request.getId().isVersionIdPartValidLong()) {
                    throw new Refused(403);
                }
                yield instance + "/_history/" + request.getId().getVersionIdPart();
            }
            case META, EXTENDED_OPERATION_INSTANCE -> {
                if (!"GET".equals(http.getMethod()) || !"$meta".equals(request.getOperation())) {
                    throw new Refused(403);
                }
                yield instance + "/$meta";
            }
            default -> throw new Refused(403);
        };
        if (!http.getRequestURI().equals("/fhir/" + route)) {
            throw new Refused(403);
        }
    }

    private static void requireJson(RequestDetails request) {
        try {
            var accept = MediaType.parseMediaTypes(request.getHeaders("Accept"));
            if (!accept.isEmpty() && accept.stream().noneMatch(type ->
                    type.isCompatibleWith(FHIR_JSON) || type.isCompatibleWith(MediaType.APPLICATION_JSON))) {
                throw new Refused(406);
            }
        } catch (IllegalArgumentException e) {
            throw new Refused(400);
        }
        request.setHeaders("Accept", List.of(FHIR_JSON.toString()));
    }

    private static byte[] readBody(HttpServletRequest http, boolean patch) throws IOException {
        String content = FhirInterceptor.contentType(http);
        if (patch ? !content.equals("application/json-patch+json")
                : !List.of("application/json", "application/fhir+json").contains(content)) {
            throw new Refused(415);
        }
        byte[] body = FhirInterceptor.body(http, 1024 * 1024);
        // HAPI accepts duplicate properties. Check JSON syntax without building a second FHIR resource.
        if (!patch) {
            try (var parser = json.getFactory().createParser(body)) {
                if (parser.nextToken() != JsonToken.START_OBJECT || parser.skipChildren().nextToken() != null) {
                    throw new Refused(400);
                }
            } catch (IOException e) {
                throw new Refused(400);
            }
        }
        return body;
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_PREPATCH)
    public void patch(RequestDetails request, PrePatchDetails patch) {
        var bundle = FhirProviders.state(request);
        var call = bundle == null ? call(request) : bundle.write(patch.getResource(), HTTPVerb.PATCH);
        if ((bundle == null && request.getRestOperationType() != PATCH) || patch.getPatchType() != PatchTypeEnum.JSON_PATCH
                || !storage.encode(patch.getResource()).equals(call.current)) {
            throw new Refused(403);
        }
        call.auth.require("read", target(call.current));
        call.patched = true;
        // HAPI can overwrite a patched ID with the URL ID before the update hook.
        try {
            var operations = json.readTree(patch.getPatchBody());
            if (!operations.isArray()) {
                throw new Refused(400);
            }
            for (var operation : operations) {
                String op = operation.path("op").asText();
                String path = operation.path("path").asText();
                if (!op.equals("test") && (path.isEmpty() || path.equals("/id") || path.equals("/resourceType"))
                        || op.equals("move") && operation.path("from").asText().equals("/id")) {
                    throw new Refused(400);
                }
            }
        } catch (IOException e) {
            throw new Refused(400);
        }
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_CREATED)
    public void creating(RequestDetails request, IBaseResource resource) {
        var bundle = FhirProviders.state(request);
        if (bundle != null) {
            // Only a POST may create. HAPI has not yet resolved forward references.
            bundle.write(resource, HTTPVerb.POST);
            storage.validate(resource);
            return;
        }
        if (request.getRestOperationType() != CREATE || !request.getResourceName().equals(resource.fhirType())) {
            throw new Refused(403);
        }
        authorize(call(request), "create", null, resource);
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_UPDATED)
    public void updating(RequestDetails request, IBaseResource previous, IBaseResource next) {
        var bundle = FhirProviders.state(request);
        if (bundle == null && request.getRestOperationType() != UPDATE && request.getRestOperationType() != PATCH) {
            throw new Refused(403);
        }
        var call = bundle == null ? call(request) : bundle.write(previous, HTTPVerb.PUT);
        authorize(call, "update", previous, next);
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_DELETED)
    public void deleting(RequestDetails request, IBaseResource previous) {
        var bundle = FhirProviders.state(request);
        if (bundle == null && request.getRestOperationType() != DELETE) {
            throw new Refused(403);
        }
        var call = bundle == null ? call(request) : bundle.write(previous, HTTPVerb.DELETE);
        authorize(call, "delete", previous, null);
        checks.check(call.change, "delete", previous, null);
    }

    private void authorize(Call call, String action, IBaseResource previous, IBaseResource next) {
        if (call.change != null || previous != null && !storage.encode(previous).equals(call.current)) {
            throw new Refused(409);
        }
        if (next != null) {
            storage.validate(next);
            if (previous != null && (!previous.fhirType().equals(next.fhirType())
                    || !previous.getIdElement().getIdPart().equals(next.getIdElement().getIdPart()))) {
                throw new Refused(400);
            }
        }
        call.change = WriteChecks.authorize(call.auth, action, call.current,
                next == null ? null : storage.encode(next), call.ifMatch);
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void beforeCommit(boolean readOnly) {
                if (!call.change.checked || next != null && call.etag == null) {
                    throw new Refused(409);
                }
            }
        });
    }

    @Hook(STORAGE_PRECOMMIT_RESOURCE_CREATED)
    public void created(RequestDetails request, IBaseResource resource) {
        var bundle = FhirProviders.state(request);
        var call = bundle == null ? call(request) : bundle.write(resource, HTTPVerb.POST);
        if (bundle != null) {
            authorize(call, "create", null, resource);
        }
        checks.check(call.change, "create", null, resource);
    }

    @Hook(STORAGE_PRECOMMIT_RESOURCE_UPDATED)
    public void updated(RequestDetails request, IBaseResource previous, IBaseResource next) {
        var bundle = FhirProviders.state(request);
        var call = bundle == null ? call(request) : bundle.write(previous, HTTPVerb.PUT);
        checks.check(call.change, "update", previous, next);
    }

    @Hook(STORAGE_TRANSACTION_PROCESSED)
    public void processed(RequestDetails request, IBaseBundle response) {
        var state = FhirProviders.state(request);
        var results = ((Bundle) response).getEntry();
        for (int i = 0; i < state.transactionEntries.size(); i++) {
            var entry = state.transactionEntries.get(i);
            var method = entry.getRequest().getMethod();
            if (method == HTTPVerb.GET) {
                continue;
            }
            var call = state.calls.get(entry);
            if (call.change == null || method == HTTPVerb.PATCH && !call.patched) {
                throw new Refused(403);
            }
            var result = results.get(i);
            if (method == HTTPVerb.DELETE) {
                result.setResource(null);
                continue;
            }
            verifyStored(call, result.getResource());
            if (call.response == null) {
                result.setResource(null);
            }
        }
    }

    private void verifyStored(Call call, IBaseResource representation) {
        var proposed = call.change.proposed;
        String id = proposed.has("id") ? proposed.get("id").asText() : representation.getIdElement().getIdPart();
        var stored = storage.existing(proposed.path("resourceType").asText(), id);
        WriteChecks.verify(call.change, stored);
        // HAPI skips the precommit update hook for an unchanged PUT.
        if (stored.equals(call.current)) {
            call.change.checked = true;
        }
        call.etag = WriteChecks.etag(stored);
        if (representation != null && !stored.equals(storage.encode(representation))) {
            throw new Refused(409);
        }
        if (call.representation && call.auth.allowed("read", target(stored), json.createObjectNode())) {
            call.response = stored;
        }
    }

    @Hook(STORAGE_PREACCESS_RESOURCES)
    public void access(RequestDetails request, IPreResourceAccessDetails details) {
        if (AuthorizedPages.handles(request) || request.getRestOperationType() == TRANSACTION) {
            // Page selection and the transaction's final representations are checked later.
            return;
        }
        var call = call(request);
        if (details.size() != 1) {
            throw new Refused(403);
        }
        var resource = details.getResource(0);
        switch (request.getRestOperationType()) {
            case READ, VREAD -> {
                var row = storage.encode(resource);
                var id = request.getId();
                if (!request.getResourceName().equals(row.path("resourceType").asText())
                        || !id.getIdPart().equals(row.path("id").asText())
                        || id.hasVersionIdPart() && !id.getVersionIdPart().equals(row.at("/meta/versionId").asText())) {
                    throw new Refused(403);
                }
                call.auth.require("read", target(row));
                call.response = row;
            }
            case CREATE, UPDATE, PATCH -> {
                verifyStored(call, resource);
                if (call.response == null) {
                    details.setDontReturnResourceAtIndex(0);
                }
            }
        }
    }

    @Hook(SERVER_OUTGOING_RESPONSE)
    public boolean outgoing(RequestDetails request, ResponseDetails response) {
        var resource = response.getResponseResource();
        if (response.getResponseCode() >= 400) {
            return true;
        }
        var operation = request.getRestOperationType();
        if (operation == TRANSACTION) {
            var state = FhirProviders.state(request);
            if (state == null || resource == null || state.response != resource) {
                throw new Refused(403);
            }
            return true;
        }
        var call = call(request);
        if (operation == DELETE) {
            response.setResponseResource(null);
            response.setResponseCode(204);
        } else if (AuthorizedPages.handles(request) || operation == READ || operation == VREAD || call.meta) {
            call.verifyRead(storage, resource);
        } else if (resource != null && !storage.encode(resource).equals(call.response)) {
            throw new Refused(403);
        }
        // HAPI 8.12 emits ETag on CREATE and UPDATE only for writes.
        if (operation == PATCH) {
            request.getResponse().addHeader("ETag", call.etag);
        }
        return true;
    }

    @Hook(SERVER_PRE_PROCESS_OUTGOING_EXCEPTION)
    public BaseServerResponseException error(Throwable failure) {
        int status = 500;
        if (failure instanceof BaseServerResponseException nativeError) {
            status = switch (nativeError.getStatusCode()) {
                case 404, 410 -> 403;
                default -> nativeError.getStatusCode();
            };
        }
        return new Refused(status);
    }
}
