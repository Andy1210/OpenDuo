// SPDX-License-Identifier: Apache-2.0
// inkfeel.h: the writing feel, the digitizer's half.
//
// The Surface Slim Pen 2 plays a continuous inking waveform by itself while
// it writes, when two things hold: the waveform was armed over Bluetooth
// (duo2-pend), and the digitizer tells the pen that it is inking. The heat
// library (libsurfacetouch_c1.so) sends the digitizer a "pen feedback" (the
// MPP 2.6 payload: feature report 0x09, header 8e a5), and the firmware
// relays two things of it to the pen, each in its own uplink window of the
// 15 ms pen cycle: the "ink indication" (bit 1 of the AttributeBmp) in the
// first, the ZfiIndication (1 = inking) in the second, and only when the
// payload's validity bitmap has the ZfiIndication's bit (0x100). Both are
// cleared after every window, so one feedback serves one window.
//
// On the Duo 2 the library never says any of that: its project configuration
// refreshes the feedback once a cycle (the window mask 0x40; the Surface Pro
// 8's is 0x500, two a cycle), never marks the indication valid, and has no
// thresholds that would make it "inking". So, while a writing feel is chosen
// in pen.conf, duo2-touchd
//   - puts the Pro 8's window mask in place of the Duo 2's, and
//   - while the tip is down, sets the three fields around the library call
//     that builds and sends the message (PostDispatchProcessing), and puts
//     the library's own values back after it.
// Proven 2026-12-29 by writing (docs/hardware/touch.md): with the stock mask
// nothing is felt. How ink starts is not touched: the library's own
// zero-force inking stays as Microsoft left it (off).
//
// The offsets are this build's. Each is checked against the instructions of
// the library that use it (kChecks) before anything is read or written, so
// another build of the library turns the writing feel off, with one log line.
//
// Pure: no I/O; duo2-touchd does the dlsym, the calls and the logging.
// Host tests: touch/tests/test_inkfeel.cpp.

#pragma once

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

namespace inkfeel {

// The two singletons, and their C++ guard variables (bit 0: constructed).
const char kPenManager[] = "_ZZN20PenProcessingManager8InstanceEvE8instance";
const char kPenManagerGuard[] = "_ZGVZN20PenProcessingManager8InstanceEvE8instance";
const char kFeedback[] = "_ZZN15FeedbackManager8InstanceEvE8instance";
const char kFeedbackGuard[] = "_ZGVZN15FeedbackManager8InstanceEvE8instance";

// PenProcessingManager: the pen windows (a bit per window type) in which the
// library refreshes the feedback (u32).
const uint32_t kMaskOffset = 0x34a8;
const uint32_t kMaskDuo2 = 0x40;
const uint32_t kMaskPro8 = 0x500;

// FeedbackManager: the payload, and its fields that are written.
const uint32_t kPayloadOffset = 0x199;
const uint32_t kPayloadLength = 0x3f;
const uint32_t kAttributeOffset = 0x1be;    // AttributeBmp ...
const uint8_t kInkBit = 0x02;               // ... the ink indication
const uint32_t kIndicationOffset = 0x1c3;   // ZfiIndication ...
const uint8_t kInking = 1;                  // ... inking
const uint32_t kValidityOffset = 0x1c7;     // PayloadValidityBmp (u16, little endian) ...
const uint32_t kValidByteOffset = kValidityOffset + 1;
const uint8_t kValidBit = 0x100 >> 8;       // ... the ZfiIndication's bit, in its high byte

// The message as sent: the report id, then the payload.
const uint32_t kReportLength = 0xba;
const uint8_t kHeader0 = 0x8e, kHeader1 = 0xa5;

// An instruction of the library that uses one of the offsets above: the
// exported function, the byte offset into it, the word expected there.
struct Check {
    const char *symbol;
    uint32_t offset;
    uint32_t word;
    const char *what;
};

const char kPenManagerInit[] =
    "_ZN20PenProcessingManager4InitERKNSt3__110shared_ptrI5TimerEERKNS1_I17PersistentStorageEEPKf";
const char kIsUpdateFeedback[] = "_ZN20PenProcessingManager19IsUpdatePenFeedbackE12eWINDOW_TYPE";
const char kPenProcessingFlow[] = "_ZN20PenProcessingManager17PenProcessingFlowER14PenProcessInfob";
const char kRunZfiPostProcess[] =
    "_ZN19HastaPostProcessing29RunZeroForceInkingPostProcessERK16PenProcessOutputR20PenPostProces"
    "singOut";
const char kPostProcessZfi[] =
    "_ZN29PenZeroForceInkingPostProcess26PostProcessZeroForceInkingER31ZeroForceInkingPostProcess"
    "InputR32ZeroForceInkingPostProcessOutput";
const char kHandleZDistance[] =
    "_ZN16ZDistanceHandler15HandleZDistanceEbf17ePEN_PROCESS_TYPEbP25ZfiPostProcessStatsOutput";
const char kUpdateZfiInfo[] =
    "_ZN20PenProcessingManager25UpdateZeroForceInkingInfoER14PenProcessInfo";
const char kUpdatePenFeedback[] =
    "_ZN20PenProcessingManager28UpdatePenFeedbackIfNecessaryER14PenProcessInfo";
const char kUpdatePenData[] =
    "_ZN15FeedbackManager13UpdatePenDataER23FeedbackPayloadFwPenV03R26FeedbackPayloadFwPenMPP2p6j";
const char kSendFeedbackV06[] = "_ZN15FeedbackManager15SendFeedbackV06EPK13EosHeatDeviceb";
const char kSendFeedbackRaw[] = "_ZN15FeedbackManager12SendFeedbackEPhtPK13EosHeatDeviceh";
const char kInitPenFeedback[] = "_ZN15FeedbackManager15InitPenFeedbackEv";

const Check kChecks[] = {
    // The window mask: set from the project's configuration, read per window.
    { kPenManagerInit, 0x2c4, 0xb9484b28, "ldr w8, [x25, #0x848] (the project's window mask)" },
    { kPenManagerInit, 0x2dc, 0xb934aa68, "str w8, [x19, #0x34a8] (the window mask)" },
    { kIsUpdateFeedback, 0x2c, 0xb974a808, "ldr w8, [x0, #0x34a8] (the window mask)" },
    { kIsUpdateFeedback, 0x30, 0x1ac12508, "lsr w8, w8, w1 (by the window type)" },
    // That FeedbackManager + 0x1c3 is the ZfiIndication: from the zero-force
    // inking's uplink indication, step by step, into the payload.
    { kPenProcessingFlow, 0x2a8, 0x9114c280, "add x0, x20, #0x530 (HastaPostProcessing)" },
    { kPenProcessingFlow, 0x2ac, 0x910d7281, "add x1, x20, #0x35c (its output)" },
    { kRunZfiPostProcess, 0x3f4, 0x9132e280,
      "add x0, x20, #0xcb8 (PenZeroForceInkingPostProcess)" },
    { kRunZfiPostProcess, 0x3f8, 0x91050262, "add x2, x19, #0x140 (its output)" },
    { kPostProcessZfi, 0x234, 0x91040260, "add x0, x19, #0x100 (ZDistanceHandler)" },
    { kHandleZDistance, 0x170, 0x3907a268, "strb w8, [x19, #0x1e8] (the uplink indication)" },
    { kPostProcessZfi, 0x27c, 0x394ba268, "ldrb w8, [x19, #0x2e8] (the uplink indication)" },
    { kPostProcessZfi, 0x280, 0x39013288, "strb w8, [x20, #0x4c] (into the output)" },
    { kUpdateZfiInfo, 0x130, 0x3953a288, "ldrb w8, [x20, #0x4e8] (the output's indication)" },
    { kUpdateZfiInfo, 0x134, 0x52826a29, "mov w9, #0x1351" },
    { kUpdateZfiInfo, 0x13c, 0x38296a68, "strb w8, [x19, x9] (PenProcessInfo + 0x1351)" },
    { kUpdatePenFeedback, 0x190, 0x52826a28, "mov w8, #0x1351" },
    { kUpdatePenFeedback, 0x194, 0x38686a68, "ldrb w8, [x19, x8] (PenProcessInfo + 0x1351)" },
    { kUpdatePenFeedback, 0x198, 0x39000fe8, "strb w8, [sp, #0x3] (the payload's byte 3)" },
    { kUpdatePenData, 0x8c, 0x39400c48, "ldrb w8, [x2, #0x3] (the payload's byte 3)" },
    { kUpdatePenData, 0x90, 0x39070e68, "strb w8, [x19, #0x1c3] (the ZfiIndication)" },
    // The validity bitmap, the ZfiIndication's bit in it (set only when the
    // project's configuration says so), cleared after each send.
    { kUpdatePenData, 0xf4, 0x52940c49, "mov w9, #0xa062 (the project's flag)" },
    { kUpdatePenData, 0xf8, 0xf9400108, "ldr x8, [x8] (the project's configuration)" },
    { kUpdatePenData, 0xfc, 0x38696908, "ldrb w8, [x8, x9] (the project's flag)" },
    { kUpdatePenData, 0x104, 0x91071e68, "add x8, x19, #0x1c7 (the validity bitmap)" },
    { kUpdatePenData, 0x10c, 0x32180129, "orr w9, w9, #0x100 (the ZfiIndication's bit)" },
    { kUpdatePenData, 0x198, 0x52804a49, "mov w9, #0x252 (the bits set every time)" },
    { kSendFeedbackV06, 0x288, 0x91067e95, "add x21, x20, #0x19f (the bitmap - 0x28)" },
    { kSendFeedbackV06, 0x2a0, 0x321a0108, "orr w8, w8, #0x40 (the bitmap, before the send)" },
    { kSendFeedbackV06, 0x6c0, 0x790052bf, "strh wzr, [x21, #0x28] (cleared after the send)" },
    // The ink indication: bit 1 of the AttributeBmp.
    { kUpdatePenFeedback, 0x15c, 0x7100095f, "cmp w10, #0x2 (the ink indication)" },
    { kUpdatePenFeedback, 0x164, 0x2a0a0529, "orr w9, w9, w10, lsl #1 (bit 1)" },
    { kUpdatePenFeedback, 0x16c, 0x3900b7e8, "strb w8, [sp, #0x2d] (the v03 payload's 0x1d)" },
    { kUpdatePenData, 0x64, 0x39407428, "ldrb w8, [x1, #0x1d] (AttributeBmp)" },
    { kUpdatePenData, 0x68, 0x39065408, "strb w8, [x0, #0x195]" },
    { kUpdatePenData, 0xcc, 0x3cc0f340, "ldur q0, [x26, #0xf] (0x187 on, with 0x195)" },
    { kUpdatePenData, 0xd8, 0x3d806e60, "str q0, [x19, #0x1b0] (so 0x195 to 0x1be)" },
    // The message: the payload behind the report id.
    { kInitPenFeedback, 0x20, 0x91066669, "add x9, x19, #0x199 (the payload's header)" },
    { kInitPenFeedback, 0x2c, 0x5294b1ca, "mov w10, #0xa58e (header 8e a5)" },
    { kSendFeedbackV06, 0x2e0, 0x91066681, "add x1, x20, #0x199 (the payload sent)" },
    { kSendFeedbackV06, 0x2e4, 0x528007e2, "mov w2, #0x3f (its length)" },
    { kSendFeedbackRaw, 0x1c8, 0x91028416, "add x22, x0, #0xa1 (the payload behind the id)" },
    { kSendFeedbackRaw, 0x1d0, 0x91028017, "add x23, x0, #0xa0 (the report)" },
    { kSendFeedbackRaw, 0x2fc, 0x52801742, "mov w2, #0xba (the report's length)" },
};

// nullptr when the library is the build the offsets are from; else what
// failed. lookup(symbol) -> the function's address (dlsym) or nullptr.
template <class Lookup>
const char *layout_check(Lookup lookup) {
    for (const Check &c : kChecks) {
        const uint8_t *f = static_cast<const uint8_t *>(lookup(c.symbol));
        if (!f) return c.symbol;
        uint32_t w;
        memcpy(&w, f + c.offset, sizeof w);
        if (w != c.word) return c.what;
    }
    return nullptr;
}

// The window mask to write, or 0 for none: the Pro 8's only over the Duo 2's
// own, and the Duo 2's back only where this daemon had replaced it.
inline uint32_t mask_to_write(bool on, bool ours, uint32_t current) {
    if (on) return current == kMaskDuo2 ? kMaskPro8 : 0;
    return ours && current == kMaskPro8 ? kMaskDuo2 : 0;
}

// Whether the library's pen report says the writing tip is down (not the
// eraser): the tip switch or a pressure, in range.
inline bool tip_down(bool in_range, bool rubber, bool tip, uint16_t pressure) {
    return in_range && !rubber && (tip || pressure > 0);
}

// The tip as the pen reports last said it, for kTipHoldMs at most. Not per
// frame: the feedback is mostly sent in frames that carry no pen report.
const uint64_t kTipHoldMs = 100;   // writing: a report every < 15 ms

struct TipState {
    bool down = false;
    uint64_t last_ms = 0;
    void report(bool tip, uint64_t now_ms) {
        down = tip;
        last_ms = now_ms;
    }
    bool is_down(uint64_t now_ms) const { return down && now_ms - last_ms <= kTipHoldMs; }
};

// The three fields around one PostDispatchProcessing, on the FeedbackManager
// instance: set before it, the library's own values back after it. (A message
// sent in between has cleared the validity bitmap by then.)
struct Marks {
    bool active = false;
    uint8_t indication = 0;
    bool valid = false, ink = false;   // the library's own bits
    void set(uint8_t *feedback) {
        indication = feedback[kIndicationOffset];
        valid = feedback[kValidByteOffset] & kValidBit;
        ink = feedback[kAttributeOffset] & kInkBit;
        feedback[kIndicationOffset] = kInking;
        feedback[kValidByteOffset] |= kValidBit;
        feedback[kAttributeOffset] |= kInkBit;
        active = true;
    }
    void restore(uint8_t *feedback) {
        if (!active) return;
        active = false;
        // unless the library wrote the field itself meanwhile
        if (feedback[kIndicationOffset] == kInking) feedback[kIndicationOffset] = indication;
        if (!valid) feedback[kValidByteOffset] &= (uint8_t)~kValidBit;
        if (!ink) feedback[kAttributeOffset] &= (uint8_t)~kInkBit;
    }
};

// Whether a message to the firmware is the pen feedback.
inline bool is_feedback(const uint8_t *data, uint32_t length) {
    return data && length == kReportLength && data[1] == kHeader0 && data[2] == kHeader1;
}

// Whether it tells the pen, in both windows, that it is inking.
inline bool says_inking(const uint8_t *data, uint32_t length) {
    if (!is_feedback(data, length)) return false;
    const uint8_t *instance_at = data + 1 - kPayloadOffset;   // offsets as in the instance
    return instance_at[kIndicationOffset] == kInking &&
           (instance_at[kValidByteOffset] & kValidBit) && (instance_at[kAttributeOffset] & kInkBit);
}

// The pen writing for kFrames reports of the digitizer and no feedback sent:
// the library sees no windows of the Pro 8's types, and the pen gets nothing
// at all. The caller then puts the Duo 2's mask back.
struct Silence {
    static const unsigned kFrames = 400;   // ~2 s of writing
    unsigned frames = 0;
    void sent() { frames = 0; }
    bool too_long(bool on, bool tip) {
        if (!on)
            frames = 0;
        else if (tip)
            frames++;
        return frames > kFrames;
    }
};

// The pen settings file (/etc/duo2/pen.conf): whether "writing_feel" is one
// of duo2-pend's feels. The last valid line counts, as there; none: the default, ink.
inline bool conf_on(const char *text) {
    static const char *const kFeels[] = { "ink", "pencil", "marker", "chisel", "brush" };
    bool on = true;
    while (*text) {
        const char *end = strchr(text, '\n');
        size_t len = end ? (size_t)(end - text) : strlen(text);
        char line[160];
        size_t n = len < sizeof line - 1 ? len : sizeof line - 1;
        memcpy(line, text, n);
        line[n] = 0;
        if (char *hash = strchr(line, '#')) *hash = 0;
        char key[40], value[40], more;
        if (sscanf(line, " %39[a-z_] = %39s %c", key, value, &more) == 2 &&
            !strcmp(key, "writing_feel")) {
            if (!strcmp(value, "off")) on = false;
            for (const char *feel : kFeels)
                if (!strcmp(value, feel)) on = true;
        }
        text += len;
        if (*text == '\n') text++;
    }
    return on;
}

}   // namespace inkfeel
