package healthcare;

import ca.uhn.fhir.jpa.searchparam.SearchParameterMap;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static healthcare.Authorization.json;

// A servlet request and its native subrequests share this probe.
final class Probe {
    final Authorization auth;
    final boolean representation;
    final List<String> events = new ArrayList<>();
    final Map<String, String> matches = new HashMap<>();
    final Map<String, ObjectNode> updates = new HashMap<>();
    SearchParameterMap query;
    String scope;
    boolean bundle;
    boolean watching;

    Probe(Authorization auth, boolean representation) {
        this.auth = auth;
        this.representation = representation;
    }

    static Probe of(RequestDetails request) {
        var probe = (Probe) request.getUserData().get(Probe.class);
        if (probe == null) {
            throw failure(403);
        }
        return probe;
    }

    void mark(String event) {
        events.add(event + (TransactionSynchronizationManager.isActualTransactionActive() ? "+" : "-"));
    }

    void watch() {
        if (!watching) {
            watching = true;
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                public void beforeCommit(boolean readOnly) {
                    mark("beforeCommit");
                }

                public void afterCompletion(int status) {
                    events.add(status == STATUS_COMMITTED ? "committed" : "rolledBack");
                    watching = false;
                }
            });
        }
    }

    boolean allowed(String action, ObjectNode resource, ObjectNode context) {
        try {
            boolean permit = auth.allowed(action, resource, context, scope);
            mark(action + (permit ? ".permit" : ".deny"));
            return permit;
        } catch (Refused e) {
            mark(action + ".failed");
            throw failure(e.getStatusCode());
        }
    }

    void require(String action, ObjectNode resource) {
        if (!allowed(action, resource, json.createObjectNode())) {
            throw failure(403);
        }
    }

    static BaseServerResponseException failure(int status) {
        return BaseServerResponseException.newInstance(status, "H4 probe refused");
    }
}
