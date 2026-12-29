package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.interceptor.api.Pointcut;
import ca.uhn.fhir.interceptor.api.IInterceptorService;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.springframework.stereotype.Component;

import static healthcare.Authorization.*;

@Component
public class WriteChecks {
    private final Storage storage;
    private final ThreadLocal<Expected> active = new ThreadLocal<>();

    static class Expected {
        final String action;
        final ObjectNode current;
        final ObjectNode proposed;
        boolean checked;

        Expected(String action, ObjectNode current, ObjectNode proposed) {
            this.action = action;
            this.current = current;
            this.proposed = proposed;
        }
    }

    WriteChecks(Storage storage, IInterceptorService interceptors) {
        this.storage = storage;
        interceptors.registerInterceptor(this);
    }

    void begin(Expected change) {
        active.set(change);
    }

    void end() {
        active.remove();
    }

    @Hook(Pointcut.STORAGE_PRECOMMIT_RESOURCE_CREATED)
    public void created(IBaseResource created) {
        check("create", null, created);
    }

    @Hook(Pointcut.STORAGE_PRECOMMIT_RESOURCE_UPDATED)
    public void updated(IBaseResource previous, IBaseResource updated) {
        check("update", previous, updated);
    }

    @Hook(Pointcut.STORAGE_PRESTORAGE_RESOURCE_DELETED)
    public void deleted(IBaseResource previous) {
        check("delete", previous, null);
    }

    private void check(String action, IBaseResource previous, IBaseResource next) {
        var change = active.get();
        if (change == null) {
            return;
        }
        if (!change.action.equals(action) || change.checked) {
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
            verify(change, storage.encode(next));
        }
        change.checked = true;
    }

    static void verify(Expected change, ObjectNode stored) {
        var actual = Changes.effective(stored);
        if (change.current == null) {
            actual.remove("id");
        }
        if (!actual.equals(Changes.effective(change.proposed))) {
            throw new Refused(409);
        }
    }
}
