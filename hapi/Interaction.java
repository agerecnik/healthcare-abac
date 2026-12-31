package healthcare;

import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.rest.api.server.IBundleProvider;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Bundle.HTTPVerb;

import static ca.uhn.fhir.rest.api.RestOperationTypeEnum.*;

// One direct request or one attempt at a Bundle entry. The request-wide budget stays on Authorization.
final class Interaction {
    final Authorization auth;
    final String clientIfMatch;
    final boolean returnRepresentation;
    ObjectNode current;
    ObjectNode authorizedResource;
    String etag;
    WriteChecks.AuthorizedChange change;
    boolean patchAuthorized;
    boolean metadata;
    SearchParameterMap searchParameters;
    IBundleProvider page;

    Interaction(Authorization auth, String clientIfMatch, boolean returnRepresentation) {
        this.auth = auth;
        this.clientIfMatch = clientIfMatch;
        this.returnRepresentation = returnRepresentation;
    }

    void activate(RequestDetails request) {
        request.getUserData().put(Interaction.class, this);
    }

    static Interaction active(RequestDetails request) {
        if (request.getUserData().get(Interaction.class) instanceof Interaction interaction) {
            return interaction;
        }
        throw new Refused(403);
    }

    static Interaction forWrite(RequestDetails request, IBaseResource resource, HTTPVerb method) {
        var bundle = BundleState.of(request);
        if (bundle != null) {
            return bundle.write(resource, method);
        }
        var operation = request.getRestOperationType();
        boolean matches = switch (method) {
            case POST -> operation == CREATE && resource.fhirType().equals(request.getResourceName());
            case PUT -> operation == UPDATE || operation == PATCH;
            case PATCH -> operation == PATCH;
            case DELETE -> operation == DELETE;
            default -> false;
        };
        if (!matches) {
            throw new Refused(403);
        }
        return active(request);
    }

    void verifyRead(Storage storage, IBaseResource resource) {
        if (page != null) {
            AuthorizedPages.verify(page, resource);
            return;
        }
        if (resource == null) {
            throw new Refused(403);
        }
        boolean matches = metadata ? "Parameters".equals(resource.fhirType())
                : storage.encode(resource).equals(authorizedResource);
        if (!matches) {
            throw new Refused(403);
        }
    }
}
