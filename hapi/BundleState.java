package healthcare;

import ca.uhn.fhir.rest.api.server.RequestDetails;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Bundle;
import org.hl7.fhir.r4.model.Bundle.BundleEntryComponent;
import org.hl7.fhir.r4.model.Bundle.HTTPVerb;

import java.util.ArrayDeque;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;

import static org.hl7.fhir.r4.model.Bundle.HTTPVerb.*;

// Native subrequests share their parent's user data. Batch entries run serially.
final class BundleState {
    private final Interaction root;
    private final Map<BundleEntryComponent, Interaction> interactions = new IdentityHashMap<>();
    private final ArrayDeque<Interaction> reads = new ArrayDeque<>();
    private List<BundleEntryComponent> transactionEntries;
    Bundle response;

    BundleState(RequestDetails request) {
        root = Interaction.active(request);
        request.getUserData().put(BundleState.class, this);
    }

    static BundleState of(RequestDetails request) {
        return (BundleState) request.getUserData().get(BundleState.class);
    }

    void beginTransaction(Bundle transaction) {
        transactionEntries = transaction.getEntry();
        reads.clear();
    }

    Interaction prepare(BundleEntryComponent entry) {
        // HAPI can retry the same entry after its If-Match was pinned to the live version.
        // Keep the original condition (including absence), but no decisions from a failed attempt.
        var previous = interactions.get(entry);
        String condition = previous == null ? entry.getRequest().getIfMatch() : previous.clientIfMatch;
        var interaction = new Interaction(root.auth, condition, root.returnRepresentation);
        interactions.put(entry, interaction);
        if (entry.getRequest().getMethod() == GET) {
            reads.add(interaction);
        }
        return interaction;
    }

    void activateRead(RequestDetails request) {
        if (reads.isEmpty()) {
            throw new Refused(403);
        }
        reads.remove().activate(request);
    }

    Interaction interaction(BundleEntryComponent entry) {
        var interaction = interactions.get(entry);
        if (interaction == null) {
            throw new Refused(403);
        }
        return interaction;
    }

    Interaction write(IBaseResource resource, HTTPVerb method) {
        for (var entry : transactionEntries) {
            var request = entry.getRequest();
            if (request.getMethod() != method && !(method == PUT && request.getMethod() == PATCH)) {
                continue;
            }
            // A POST has no assigned ID yet. PATCH hooks receive the target instead of the Binary.
            boolean matches = method == POST ? entry.getResource() == resource
                    : request.getUrl().equals(resource.fhirType() + "/" + resource.getIdElement().getIdPart());
            if (matches) {
                return interaction(entry);
            }
        }
        throw new Refused(403);
    }

    void verifyWrites(WriteChecks checks, Bundle result) {
        for (int i = 0; i < transactionEntries.size(); i++) {
            var entry = transactionEntries.get(i);
            var method = entry.getRequest().getMethod();
            if (method == GET) {
                continue;
            }
            var interaction = interaction(entry);
            if (interaction.change == null || method == PATCH && !interaction.patchAuthorized) {
                throw new Refused(403);
            }
            var responseEntry = result.getEntry().get(i);
            if (method != DELETE) {
                checks.verifyStoredResource(interaction, responseEntry.getResource());
            }
            if (method == DELETE || interaction.authorizedResource == null) {
                responseEntry.setResource(null);
            }
        }
    }
}
