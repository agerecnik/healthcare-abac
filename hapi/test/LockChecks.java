package healthcare;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import jakarta.servlet.ServletRequestEvent;
import jakarta.servlet.ServletRequestListener;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.stereotype.Component;

import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.LockSupport;
import java.util.concurrent.locks.ReentrantReadWriteLock;

import static ca.uhn.fhir.interceptor.api.Pointcut.STORAGE_PREACCESS_RESOURCES;

// Test image only. A servlet listener sees the request before the clinical filter takes the lock.
@Component
public class LockChecks implements ServletRequestListener {
    private final ReentrantReadWriteLock lock;

    LockChecks(FhirRequestFilter filter) {
        lock = filter.clinicalLock;
    }

    @Override
    public void requestInitialized(ServletRequestEvent event) {
        var request = (HttpServletRequest) event.getServletRequest();
        if ("true".equals(request.getHeader("X-Interrupt-Wait"))) {
            var waiter = Thread.currentThread();
            Thread.startVirtualThread(() -> interruptWhenQueued(waiter));
        }
    }

    private void interruptWhenQueued(Thread waiter) {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
        while (System.nanoTime() < deadline) {
            if (lock.hasQueuedThread(waiter)) {
                waiter.interrupt();
                return;
            }
            LockSupport.parkNanos(TimeUnit.MILLISECONDS.toNanos(10));
        }
    }

    @Hook(STORAGE_PREACCESS_RESOURCES)
    public void checkBundleThread(RequestDetails request) {
        // A batch worker on a different thread would run outside the enclosing request's lock.
        if (BundleState.of(request) != null && !lock.isWriteLockedByCurrentThread()) {
            throw new IllegalStateException("Bundle entry ran outside the exclusive lock");
        }
    }
}
