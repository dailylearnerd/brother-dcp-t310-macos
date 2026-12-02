#include <stdbool.h>
#include <stdint.h>

// WebKit can pass blocks with no runtime signature. Use its declared callback ABI.
void br310_reply_policy(void *callback, intptr_t policy) {
    ((void (^)(intptr_t))callback)(policy);
}

void br310_reply_confirmation(void *callback, bool allowed) {
    ((void (^)(bool))callback)(allowed);
}

void br310_reply_object(void *callback, void *object) {
    ((void (^)(void *))callback)(object);
}
