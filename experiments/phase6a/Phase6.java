package healthcare;

import com.zaxxer.hikari.HikariDataSource;
import org.apache.coyote.AbstractProtocol;
import org.apache.tomcat.util.threads.ThreadPoolExecutor;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.boot.web.embedded.tomcat.TomcatWebServer;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;
import java.io.IOException;
import java.lang.management.ManagementFactory;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.locks.Lock;
import java.util.concurrent.locks.ReentrantLock;
import java.util.concurrent.locks.ReentrantReadWriteLock;

// Only in the isolated image. Change modes between completed groups, with no requests in flight.
@Component
public class Phase6 {
    private static final Path dir = Path.of("/faults");
    private static final ReentrantLock serial = new ReentrantLock(true);
    static ReentrantReadWriteLock concurrent;
    private static final ThreadLocal<String> probe = new ThreadLocal<>();
    private static final ConcurrentHashMap<String, Thread> waiters = new ConcurrentHashMap<>();
    static final AtomicInteger callbacks = new AtomicInteger();
    static final AtomicInteger lookups = new AtomicInteger();
    static final AtomicInteger calls = new AtomicInteger();
    static Semaphore slots;
    static Semaphore writeSlots;

    static void track(String id) {
        if (id != null && id.matches("[a-z0-9]+")) {
            probe.set(id);
            waiters.put(id, Thread.currentThread());
            mark("queued");
        }
    }

    static Lock lock(boolean read) {
        if (!Files.exists(dir.resolve("rw"))) {
            return serial;
        }
        return read ? concurrent.readLock() : concurrent.writeLock();
    }

    static void finished() {
        var id = probe.get();
        if (id != null) {
            waiters.remove(id);
            probe.remove();
            signal(id, "released");
        }
    }

    static void mark(String stage) {
        String id = probe.get();
        if (id == null) {
            return;
        }
        signal(id, stage);
        var hold = dir.resolve(id + "." + stage + ".hold");
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(8);
        while (Files.exists(hold)) {
            if (System.nanoTime() >= deadline) {
                throw new Refused(503);
            }
            try {
                Thread.sleep(10);
            } catch (InterruptedException e) {
                throw new Refused(503);
            }
        }
    }

    private static void signal(String id, String stage) {
        try {
            Files.writeString(dir.resolve(id + "." + stage), Long.toString(System.nanoTime()));
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    @EventListener
    public void start(ApplicationReadyEvent event) throws Exception {
        var context = (ServletWebServerApplicationContext) event.getApplicationContext();
        var pool = context.getBean(DataSource.class).unwrap(HikariDataSource.class);
        var db = pool.getHikariPoolMXBean();
        var server = (TomcatWebServer) context.getWebServer();
        var connector = server.getTomcat().getConnector();
        var protocol = (AbstractProtocol<?>) connector.getProtocolHandler();
        var workers = (ThreadPoolExecutor) protocol.getExecutor();
        var cpu = (com.sun.management.OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
        Files.writeString(dir.resolve("runtime"), "hikariMax=" + pool.getMaximumPoolSize()
                + " minIdle=" + pool.getMinimumIdle() + " borrowMs=" + pool.getConnectionTimeout()
                + " workers=" + workers.getMaximumPoolSize() + " minThreads=" + workers.getCorePoolSize()
                + " connections=" + protocol.getMaxConnections() + " acceptCount=" + protocol.getAcceptCount()
                + " cpus=" + Runtime.getRuntime().availableProcessors() + " heapMax=" + Runtime.getRuntime().maxMemory()
                + " slots=" + slots.availablePermits() + " exclusive=" + (writeSlots == null ? 0 : writeSlots.availablePermits()));
        Thread.ofPlatform().daemon().name("phase6-sampler").start(() -> {
            try (var out = Files.newBufferedWriter(dir.resolve("metrics.csv"))) {
                out.write("ms,db,idle,waiting,busy,free,readers,writers,queue,callbacks,lookups,calls,cpuNs,heap\n");
                while (true) {
                    waiters.forEach((id, thread) -> {
                        if (concurrent.hasQueuedThread(thread) || serial.hasQueuedThread(thread)) {
                            if (!Files.exists(dir.resolve(id + ".waiting"))) {
                                signal(id, "waiting");
                            }
                            if (Files.exists(dir.resolve(id + ".interrupt"))) {
                                thread.interrupt();
                            }
                        }
                    });
                    var vm = Runtime.getRuntime();
                    out.write(System.currentTimeMillis() + "," + db.getActiveConnections() + "," + db.getIdleConnections()
                            + "," + db.getThreadsAwaitingConnection() + "," + workers.getActiveCount()
                            + "," + (slots.availablePermits() + (writeSlots == null ? 0 : writeSlots.availablePermits()))
                            + "," + concurrent.getReadLockCount()
                            + "," + (serial.isLocked() || concurrent.isWriteLocked() ? 1 : 0)
                            + "," + (serial.getQueueLength() + concurrent.getQueueLength())
                            + "," + callbacks.get() + "," + lookups.get() + "," + calls.get()
                            + "," + cpu.getProcessCpuTime() + "," + (vm.totalMemory() - vm.freeMemory()) + "\n");
                    out.flush();
                    Thread.sleep(20);
                }
            } catch (Exception e) {
                throw new IllegalStateException(e);
            }
        });
    }
}
