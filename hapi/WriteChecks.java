package healthcare;

import ca.uhn.fhir.interceptor.model.PrePatchDetails;
import ca.uhn.fhir.rest.api.PatchTypeEnum;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.io.IOException;

import static healthcare.Authorization.*;

final class WriteChecks {
    private final Storage storage;

    static class AuthorizedChange {
        final String action;
        final ObjectNode current;
        final ObjectNode proposed;
        private boolean verified;

        AuthorizedChange(String action, ObjectNode current, ObjectNode proposed) {
            this.action = action;
            this.current = current;
            this.proposed = proposed;
        }
    }

    WriteChecks(Storage storage) {
        this.storage = storage;
    }

    static String etag(ObjectNode resource) {
        return "W/\"" + resource.at("/meta/versionId").asText() + "\"";
    }

    void authorizePatch(Interaction interaction, PrePatchDetails patch) {
        if (patch.getPatchType() != PatchTypeEnum.JSON_PATCH
                || !storage.encode(patch.getResource()).equals(interaction.current)) {
            throw new Refused(403);
        }
        interaction.auth.require("read", target(interaction.current));
        interaction.patchAuthorized = true;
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

    void authorizeWrite(Interaction interaction, String action, IBaseResource previous, IBaseResource next) {
        if (interaction.change != null || previous != null && !storage.encode(previous).equals(interaction.current)) {
            throw new Refused(409);
        }
        if (next != null) {
            storage.validate(next);
            if (previous != null && (!previous.fhirType().equals(next.fhirType())
                    || !previous.getIdElement().getIdPart().equals(next.getIdElement().getIdPart()))) {
                throw new Refused(400);
            }
        }
        var current = interaction.current;
        var proposed = next == null ? null : storage.encode(next);
        boolean matched = current != null && etag(current).equals(interaction.clientIfMatch);
        var resource = current == null ? json.createObjectNode() : target(current);
        var context = json.createObjectNode().put("versionMatched", matched);
        if (proposed != null) {
            String type = proposed.path("resourceType").asText();
            resource.put("resourceType", type);
            resource.set("proposedResource", select(proposed, config.path("fields").path(type)));
            if (current != null) {
                context.set("changedPaths", Changes.between(current, proposed));
            }
        }
        interaction.auth.require(action, resource, context, null);
        // Check the original condition after authorization so a conflict cannot reveal a hidden version.
        if (interaction.clientIfMatch != null && !matched) {
            throw new Refused(412);
        }
        var change = new AuthorizedChange(action, current, proposed);
        interaction.change = change;
        requireVerificationBeforeCommit(change, interaction);
    }

    // Both the change and the stored version must be verified before Spring can commit.
    private static void requireVerificationBeforeCommit(AuthorizedChange change, Interaction interaction) {
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void beforeCommit(boolean readOnly) {
                if (!change.verified || change.proposed != null && interaction.etag == null) {
                    throw new Refused(409);
                }
            }
        });
    }

    void verifyChange(Interaction interaction, String action, IBaseResource previous, IBaseResource next) {
        var change = interaction.change;
        if (change == null || !change.action.equals(action) || change.verified) {
            throw new Refused(409);
        }
        if (previous != null) {
            var stored = storage.encode(previous);
            if (!Changes.effective(stored).equals(Changes.effective(change.current))
                    || !stored.at("/meta/versionId").equals(change.current.at("/meta/versionId"))) {
                throw new Refused(409);
            }
        }
        if (next != null) {
            verifyContent(change, storage.encode(next));
        }
        change.verified = true;
    }

    void verifyStoredResource(Interaction interaction, IBaseResource representation) {
        var change = interaction.change;
        var proposed = change.proposed;
        String id = proposed.has("id") ? proposed.get("id").asText() : representation.getIdElement().getIdPart();
        var stored = storage.existing(proposed.path("resourceType").asText(), id);
        verifyContent(change, stored);
        // HAPI skips the precommit update hook for an unchanged PUT.
        if (stored.equals(change.current)) {
            change.verified = true;
        }
        interaction.etag = etag(stored);
        if (representation != null && !stored.equals(storage.encode(representation))) {
            throw new Refused(409);
        }
        if (interaction.returnRepresentation && interaction.auth.canRead(stored, null)) {
            interaction.authorizedResource = stored;
        }
    }

    private static void verifyContent(AuthorizedChange change, ObjectNode stored) {
        var actual = Changes.effective(stored);
        if (change.current == null && !change.proposed.has("id")) {
            actual.remove("id");
        }
        if (!actual.equals(Changes.effective(change.proposed))) {
            throw new Refused(409);
        }
    }
}
