"""Apply the probe only to disposable source copies in the Docker build."""
import sys
from pathlib import Path


def replace(name, old, new):
    path = Path(name + ".java")
    src = path.read_text()
    assert src.count(old) == 1, (name, old)
    path.write_text(src.replace(old, new))


f = "FhirRequestFilter"
assert sys.argv[1] in ("6a", "6b")
bindings = "Phase6.slots = readSlots;\n        Phase6.concurrent = clinicalLock;"
if sys.argv[1] == "6a":
    # Recreate the 12 shared admissions and two experimental lock modes.
    replace(f, "readSlots = new Semaphore(4)", "readSlots = new Semaphore(12)")
    replace(f, "var slots = read ? readSlots : writeSlots;", "var slots = readSlots;")
    replace(f, "Lock lock = read ? clinicalLock.readLock() : clinicalLock.writeLock();",
            "Lock lock = Phase6.lock(read);")
    replace(f, "int status = e instanceof InterruptedException ? 503 : 400;", "int status = 400;")
else:
    # Observe the actual filter's lock and admission counters without changing their behavior.
    bindings += "\n        Phase6.writeSlots = writeSlots;"
replace(f, "this.storage = storage;", "this.storage = storage;\n        " + bindings)
replace(f, """                reply.getWriter().write(storage.attributes(json.readTree(body(http, 4096))).toString());""",
        """                Phase6.lookups.incrementAndGet();
                Phase6.callbacks.incrementAndGet();
                try {
                    reply.getWriter().write(storage.attributes(json.readTree(body(http, 4096))).toString());
                } finally {
                    Phase6.callbacks.decrementAndGet();
                }""")
replace(f, "acquired = lock.tryLock", 'Phase6.track(http.getHeader("X-Probe"));\n                acquired = lock.tryLock')
replace(f, 'http.setAttribute(', 'Phase6.mark("locked");\n                http.setAttribute(')
replace(f, 'slots.release();', 'slots.release();\n                Phase6.finished();')
replace("Authorization", "long remaining = deadline", "Phase6.calls.incrementAndGet();\n        long remaining = deadline")
read = 'interaction.auth.require("read", target(row));'
replace("FhirAuthorization", read, 'Phase6.mark("decision");\n                ' + read)
writes = "var result = dao.transactionNested(request, writes);"
replace("FhirProviders", writes, writes + '\n            Phase6.mark("commit");')
rows = "var rows = Storage.candidates(source);"
replace("AuthorizedPages", rows, rows + '\n        Phase6.mark("selected");')
