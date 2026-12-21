// SPDX-License-Identifier: Apache-2.0
// duo2-touchd <-> duo2-pend: AutoBond's two messages that are not state (the
// pure rules, no I/O; host-tested in touch/tests).
//
// duo2-pend listens on a root-only SOCK_SEQPACKET socket, /run/duo2-pen/touchd
// (0600); duo2-touchd connects to it and sends or takes one message per
// packet, its first byte the kind:
//  - 'R' + the digitizer's input report 0x6e, "a pen in range" (12 bytes: the
//    pen's id, an address field, the info bits), to duo2-pend, which decides
//    whether to pair the pen (the stock TouchPenService's rules);
//  - 'T' + output report 0x6f (28 bytes: the pen's id, its address, the
//    address type and the pairing's Temporary Key), from duo2-pend: written to
//    the digitizer as it is (the firmware hands it to the pen), and answered
//    with 'A' + 0 (written) or an errno. The key is never logged, and the
//    buffer is wiped after the write.
// Nothing else is accepted: no other report reaches the digitizer this way.
// The host state (0x70, 0x56, 0x38) stays in duo2-pend's state file
// (autobond.h).
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>

namespace penlink {

const uint8_t kMsgReport = 'R';
const uint8_t kMsgTk = 'T';
const uint8_t kMsgAck = 'A';
const uint8_t kReportInRange = 0x6e;
const size_t kInRangeSize = 12;   // the report id, 4 + 6 bytes, the info bits
const uint8_t kReportTk = 0x6f;
const size_t kTkSize = 28;        // the report id, 4 + 6 + 1 + 16 bytes
const size_t kMaxMessage = 64;    // a longer packet is no message of ours

// A report read from the digitizer -> the message for duo2-pend (out:
// 1 + kInRangeSize bytes). 0 when it is not 0x6e or too short.
inline size_t in_range_message(const uint8_t *report, long n, uint8_t out[1 + kInRangeSize]) {
    if (!report || n < (long)kInRangeSize || report[0] != kReportInRange) return 0;
    out[0] = kMsgReport;
    memcpy(out + 1, report, kInRangeSize);
    return 1 + kInRangeSize;
}

// A message from duo2-pend: is it the one report it may ask to write?
inline bool tk_message(const uint8_t *msg, long n) {
    return msg && n == (long)(1 + kTkSize) && msg[0] == kMsgTk && msg[1] == kReportTk;
}

// The answer to it: 0 written, else the errno (at most 255).
inline void ack_message(int err, uint8_t out[2]) {
    out[0] = kMsgAck;
    out[1] = (uint8_t)(err < 0 ? 255 : err > 255 ? 255 : err);
}

// Clear a buffer that held a key (not optimised away).
inline void wipe(void *p, size_t n) {
    volatile uint8_t *b = (volatile uint8_t *)p;
    while (n--) *b++ = 0;
}

}  // namespace penlink
