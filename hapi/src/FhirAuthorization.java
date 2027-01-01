package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.interceptor.model.PrePatchDetails;
import ca.uhn.fhir.rest.api.RequestTypeEnum;
import ca.uhn.fhir.rest.api.server.IPreResourceAccessDetails;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.api.server.ResponseDetails;
import ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException;
import com.fasterxml.jackson.core.JsonToken;
import jakarta.servlet.http.HttpServletRequest;
import org.hl7.fhir.instance.model.api.IBaseBundle;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Bundle;
import org.hl7.fhir.r4.model.Bundle.HTTPVerb;
import org.springframework.http.MediaType;

import java.io.IOException;
import java.util.List;

import static ca.uhn.fhir.interceptor.api.Pointcut.*;
import static ca.uhn.fhir.rest.api.RestOperationTypeEnum.*;
import static healthcare.Authorization.*;

public class FhirAuthorization {
    private static final MediaType FHIR_JSON = MediaType.valueOf("application/fhir+json");
    private final Storage storage;
    private final WriteChecks checks;

    FhirAuthorization(Storage storage) {
        this.storage = storage;
        this.checks = new WriteChecks(storage);
    }

    @Hook(SERVER_INCOMING_REQUEST_POST_PROCESSED)
    public boolean incoming(RequestDetails request, HttpServletRequest http) throws IOException {
        var auth = (Authorization) http.getAttribute(Authorization.class.getName());
        if (auth == null) {
            throw new Refused(403);
        }
        requireJson(request);
        if (AuthorizedPages.handles(request)) {
            new Interaction(auth, null, false).activate(request);
            AuthorizedPages.checkRoute(request, http);
            return true;
        }
        var prefer = request.getHeaders("Prefer");
        if (!prefer.isEmpty() && !prefer.equals(List.of("return=minimal"))
                && !prefer.equals(List.of("return=representation"))) {
            throw new Refused(400);
        }
        var interaction = new Interaction(auth, request.getHeader("If-Match"), prefer.contains("return=representation"));
        interaction.activate(request);
        var operation = request.getRestOperationType();
        if (operation == TRANSACTION) {
            if (!List.of("", "/").contains(FhirRequestFilter.clinicalPath(http)) || interaction.clientIfMatch != null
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
            interaction.current = storage.existing(request.getResourceName(), request.getId().getIdPart());
            if (operation != DELETE) {
                // HAPI checks If-Match before prepatch. Pin its check to the locked version.
                // WriteChecks still enforces the client's original condition after authorization.
                request.setHeaders("If-Match", List.of(WriteChecks.etag(interaction.current)));
            }
        }
        return true;
    }

    @Hook(SERVER_INCOMING_REQUEST_PRE_HANDLED)
    public void read(RequestDetails request) {
        if (request.getRequestType() != RequestTypeEnum.GET || AuthorizedPages.handles(request)) {
            return;
        }
        var bundle = BundleState.of(request);
        if (bundle != null) {
            bundle.activateRead(request);
            // HAPI 8.12 uses the binding's default VREAD for ordinary GETs in a batch.
            if (request.getRestOperationType() == VREAD && !request.getId().hasVersionIdPart()) {
                request.setRestOperationType(READ);
            }
        }
        var interaction = Interaction.active(request);
        if (request.getRestOperationType() == READ) {
            return;
        }
        var current = storage.existing(request.getResourceName(), request.getId().getIdPart());
        switch (request.getRestOperationType()) {
            case VREAD -> {
                interaction.auth.require("history", target(current));
                interaction.auth.require("read", target(current));
            }
            case META, EXTENDED_OPERATION_INSTANCE -> {
                interaction.auth.require("meta", target(current));
                interaction.metadata = true;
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
        if (!FhirRequestFilter.clinicalPath(http).equals("/" + route)) {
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
        String content = FhirRequestFilter.contentType(http);
        boolean supported = patch ? content.equals(FhirRequestFilter.JSON_PATCH)
                : List.of("application/json", "application/fhir+json").contains(content);
        if (!supported) {
            throw new Refused(415);
        }
        byte[] body = FhirRequestFilter.body(http, 1024 * 1024);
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
        var interaction = Interaction.forWrite(request, patch.getResource(), HTTPVerb.PATCH);
        checks.authorizePatch(interaction, patch);
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_CREATED)
    public void creating(RequestDetails request, IBaseResource resource) {
        var interaction = Interaction.forWrite(request, resource, HTTPVerb.POST);
        if (BundleState.of(request) != null) {
            // Only a POST may create. HAPI has not yet resolved forward references.
            storage.validate(resource);
            return;
        }
        checks.authorizeWrite(interaction, "create", null, resource);
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_UPDATED)
    public void updating(RequestDetails request, IBaseResource previous, IBaseResource next) {
        var interaction = Interaction.forWrite(request, previous, HTTPVerb.PUT);
        checks.authorizeWrite(interaction, "update", previous, next);
    }

    @Hook(STORAGE_PRESTORAGE_RESOURCE_DELETED)
    public void deleting(RequestDetails request, IBaseResource previous) {
        var interaction = Interaction.forWrite(request, previous, HTTPVerb.DELETE);
        checks.authorizeWrite(interaction, "delete", previous, null);
        checks.verifyChange(interaction, "delete", previous, null);
    }

    @Hook(STORAGE_PRECOMMIT_RESOURCE_CREATED)
    public void created(RequestDetails request, IBaseResource resource) {
        var interaction = Interaction.forWrite(request, resource, HTTPVerb.POST);
        if (BundleState.of(request) != null) {
            checks.authorizeWrite(interaction, "create", null, resource);
        }
        checks.verifyChange(interaction, "create", null, resource);
    }

    @Hook(STORAGE_PRECOMMIT_RESOURCE_UPDATED)
    public void updated(RequestDetails request, IBaseResource previous, IBaseResource next) {
        var interaction = Interaction.forWrite(request, previous, HTTPVerb.PUT);
        checks.verifyChange(interaction, "update", previous, next);
    }

    @Hook(STORAGE_TRANSACTION_PROCESSED)
    public void verifyTransactionWrites(RequestDetails request, IBaseBundle response) {
        BundleState.of(request).verifyWrites(checks, (Bundle) response);
    }

    @Hook(STORAGE_PREACCESS_RESOURCES)
    public void access(RequestDetails request, IPreResourceAccessDetails details) {
        if (AuthorizedPages.handles(request) || request.getRestOperationType() == TRANSACTION) {
            // Page selection and the transaction's final representations are checked later.
            return;
        }
        var interaction = Interaction.active(request);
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
                interaction.auth.require("read", target(row));
                interaction.authorizedResource = row;
            }
            case CREATE, UPDATE, PATCH -> {
                checks.verifyStoredResource(interaction, resource);
                if (interaction.authorizedResource == null) {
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
            var state = BundleState.of(request);
            if (state == null || resource == null || state.response != resource) {
                throw new Refused(403);
            }
            return true;
        }
        var interaction = Interaction.active(request);
        if (operation == DELETE) {
            response.setResponseResource(null);
            response.setResponseCode(204);
        } else if (AuthorizedPages.handles(request) || operation == READ || operation == VREAD || interaction.metadata) {
            interaction.verifyRead(storage, resource);
        } else if (resource != null && !storage.encode(resource).equals(interaction.authorizedResource)) {
            throw new Refused(403);
        }
        // HAPI 8.12 emits ETag on CREATE and UPDATE only for writes.
        if (operation == PATCH) {
            request.getResponse().addHeader("ETag", interaction.etag);
        }
        return true;
    }

    @Hook(SERVER_PRE_PROCESS_OUTGOING_EXCEPTION)
    public BaseServerResponseException error(Throwable failure) {
        int status = failure instanceof BaseServerResponseException e ? e.getStatusCode() : 500;
        return new Refused(Refused.safeStatus(status));
    }
}
