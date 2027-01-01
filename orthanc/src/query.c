#include <orthanc/OrthancCPlugin.h>
#include <string.h>

// Both Python callbacks get a dictionary and lose all but the last includefield.
// The SDK exposes the original pairs on the same HTTP worker as the REST callback.
static _Thread_local char fields[4097];

static int32_t collect(OrthancPluginHttpMethod method, const char *uri, const char *ip,
                       uint32_t headers, const char *const *names, const char *const *values,
                       uint32_t count, const char *const *keys, const char *const *args) {
    fields[0] = 0;
    // Only the authorized QIDO callback consumes the fields. It owns the route.
    if (method != OrthancPluginHttpMethod_Get) {
        return 1;
    }
    size_t used = 0;
    for (uint32_t i = 0; i < count; i++) {
        if (strcmp(keys[i], "includefield") == 0) {
            size_t length = strlen(args[i]);
            if (!length || used + length + (used != 0) >= sizeof(fields)) {
                return 0;
            }
            if (used) {
                fields[used++] = ',';
            }
            memcpy(fields + used, args[i], length + 1);
            used += length;
        }
    }
    return 1;
}

const char *includeFields(void) { return fields; }
const char *OrthancPluginGetName(void) { return "query-fields"; }
const char *OrthancPluginGetVersion(void) { return "1"; }
void OrthancPluginFinalize(void) {}

int32_t OrthancPluginInitialize(OrthancPluginContext *context) {
    OrthancPluginRegisterIncomingHttpRequestFilter2(context, collect);
    return 0;
}
