"""Instrument disposable Java source copies, never the application checkout."""
from pathlib import Path


def replace(name, old, new):
    path = Path(name + ".java")
    src = path.read_text()
    assert src.count(old) == 1, (name, old)
    path.write_text(src.replace(old, new))


f = "FhirRequestFilter"
replace(f, '        try {\n            if (!configuration.isReady())',
        '''        ReadTrace.start(http.getHeader("X-Trace"), "/attributes".equals(http.getRequestURI()));
        try {
            if (!configuration.isReady())''')
replace(f, '            if (reader &&', '            ReadTrace.stage("routing");\n            if (reader &&')
replace(f, 'var slots = read ? readSlots : writeSlots;',
        '''// Only switch between groups when the client has no requests in flight.
            boolean serial = java.nio.file.Files.exists(ReadTrace.serialized);
            ReadTrace.stage("admission");
            var slots = serial ? ReadTrace.slots : read ? readSlots : writeSlots;''')
replace(f, 'Lock lock = read ?', 'Lock lock = serial ? ReadTrace.mutex : read ?')
replace(f, 'http.setAttribute(', '''ReadTrace.stage("dispatch");
                ReadTrace.number("holders", serial ? 1 : clinicalLock.getReadLockCount());
                http.setAttribute(''')
replace(f, '""");\n        }\n    }', '""");\n        } finally {\n            ReadTrace.finish(reply.getStatus());\n        }\n    }')

replace("Authorization", '.header("X-Server", "hapi")',
        '.header("X-Server", "hapi")\n                .header("X-Trace", ReadTrace.id())')
replace("Authorization", 'if (response.statusCode() == 401)',
        'ReadTrace.number(endpoint, response.statusCode());\n            if (response.statusCode() == 401)')
replace("Authorization", 'return switch (decision)',
        '''ReadTrace.stage("PERMIT".equals(decision) ? "permitted" : "DENY".equals(decision) ? "denied" : "invalid");
        return switch (decision)''')
replace("Storage", 'var lookup = config.path("lookups")',
        'ReadTrace.provider(request.path("name").asText());\n        var lookup = config.path("lookups")')
replace("Storage", 'return result;\n    }', 'ReadTrace.number("rows", result.size());\n        return result;\n    }')

hooks = "FhirAuthorization"
replace(hooks, 'if (details.size() != 1)', 'ReadTrace.stage("preAccess");\n        if (details.size() != 1)')
read = 'interaction.auth.require("read", target(row));'
replace(hooks, read, 'ReadTrace.stage("authorization");\n                ' + read)
verify = 'interaction.verifyRead(storage, resource);'
replace(hooks, verify, '''ReadTrace.stage("verification");
            // Calibration only. Simulate a missing outgoing representation after a successful decision.
            boolean missing = !ReadTrace.id().isEmpty() && java.nio.file.Files.exists(java.nio.file.Path.of("/faults/missing-response"));
            interaction.verifyRead(storage, missing ? null : resource);
            ReadTrace.stage("verified");''')
replace(hooks, 'return new Refused(Refused.safeStatus(status));',
        'ReadTrace.number("exception", status);\n        return new Refused(Refused.safeStatus(status));')
