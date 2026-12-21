// SPDX-License-Identifier: Apache-2.0
// Host test of the duo2-touchd <-> duo2-pend messages (penlink.h):
//   touch/tests/run.sh
#include <stdio.h>

#include "../penlink.h"

static int failures = 0;
#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            fprintf(stderr, "%s:%d: FAILED: %s\n", __FILE__, __LINE__, #cond);                     \
            failures++;                                                                            \
        }                                                                                          \
    } while (0)

using namespace penlink;

static void in_range() {
    // 0x6e as the digitizer sends it (placeholder id, address field zero).
    const uint8_t r[12] = { 0x6e, 0x01, 0x02, 0x03, 0x04, 0, 0, 0, 0, 0, 0, 0x06 };
    uint8_t m[13];
    CHECK(in_range_message(r, 12, m) == 13);
    CHECK(m[0] == 'R' && !memcmp(m + 1, r, 12));
    // A longer read is cut to the report's size.
    uint8_t longer[16] = {};
    memcpy(longer, r, 12);
    CHECK(in_range_message(longer, 16, m) == 13);
    // Too short, another report, nothing.
    CHECK(in_range_message(r, 11, m) == 0);
    const uint8_t other[12] = { 0x6f };
    CHECK(in_range_message(other, 12, m) == 0);
    CHECK(in_range_message(nullptr, 12, m) == 0);
}

static void tk() {
    uint8_t m[29] = { 'T', 0x6f };
    CHECK(tk_message(m, 29));
    CHECK(!tk_message(m, 28));    // one byte short
    CHECK(!tk_message(m, 30));    // one too many
    m[1] = 0x70;                  // any other report: never written
    CHECK(!tk_message(m, 29));
    m[1] = 0x6f;
    m[0] = 'R';
    CHECK(!tk_message(m, 29));
    CHECK(!tk_message(nullptr, 29));
    uint8_t a[2];
    ack_message(0, a);
    CHECK(a[0] == 'A' && a[1] == 0);
    ack_message(11, a);
    CHECK(a[1] == 11);
    ack_message(1000, a);
    CHECK(a[1] == 255);
    uint8_t key[16];
    memset(key, 0x5a, sizeof key);
    wipe(key, sizeof key);
    for (unsigned i = 0; i < sizeof key; i++) CHECK(key[i] == 0);
}

int main() {
    in_range();
    tk();
    if (failures) {
        fprintf(stderr, "test_penlink: %d failure(s)\n", failures);
        return 1;
    }
    printf("test_penlink: ok\n");
    return 0;
}
