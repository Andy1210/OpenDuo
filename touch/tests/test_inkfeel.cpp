// SPDX-License-Identifier: Apache-2.0
// Host test of the writing feel's half in the heat library (inkfeel.h):
//   touch/tests/run.sh
// With an argument, instead: the layout checks against a real library file
// (an AArch64 ELF with its dynamic symbols), as a phone's stock one:
//   test_inkfeel libsurfacetouch_c1.so
#include <elf.h>
#include <stdio.h>
#include <string.h>

#include <map>
#include <string>
#include <vector>

#include "../inkfeel.h"

static int failures = 0;
#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            fprintf(stderr, "%s:%d: FAILED: %s\n", __FILE__, __LINE__, #cond);                     \
            failures++;                                                                            \
        }                                                                                          \
    } while (0)

// A fake library: each symbol a buffer with the expected words at their offsets.
struct FakeLib {
    std::map<std::string, std::vector<uint8_t>> code;
    FakeLib() {
        for (const inkfeel::Check &c : inkfeel::kChecks) {
            std::vector<uint8_t> &f = code[c.symbol];
            if (f.size() < c.offset + 4) f.resize(c.offset + 4, 0);
            memcpy(f.data() + c.offset, &c.word, 4);
        }
    }
    const void *operator()(const char *symbol) const {
        auto it = code.find(symbol);
        return it == code.end() ? nullptr : it->second.data();
    }
};

static void layout() {
    FakeLib lib;
    CHECK(inkfeel::layout_check(lib) == nullptr);
    // Another build: any one word off, or any function gone.
    for (const inkfeel::Check &c : inkfeel::kChecks) {
        FakeLib other;
        other.code[c.symbol][c.offset] ^= 0x20;
        const char *bad = inkfeel::layout_check(other);
        CHECK(bad && !strcmp(bad, c.what));
        other.code.erase(c.symbol);
        bad = inkfeel::layout_check(other);
        CHECK(bad && !strcmp(bad, c.symbol));
    }
}

static void mask() {
    using namespace inkfeel;
    CHECK(mask_to_write(true, false, kMaskDuo2) == kMaskPro8);
    CHECK(mask_to_write(true, true, kMaskDuo2) == kMaskPro8);   // the library re-initialised
    CHECK(mask_to_write(true, true, kMaskPro8) == 0);
    CHECK(mask_to_write(true, false, 0x80) == 0);   // not known: never written over
    CHECK(mask_to_write(false, true, kMaskPro8) == kMaskDuo2);
    CHECK(mask_to_write(false, false, kMaskPro8) == 0);   // not ours to put back
    CHECK(mask_to_write(false, true, kMaskDuo2) == 0);
    CHECK(mask_to_write(false, true, 0x80) == 0);
}

static void tip() {
    CHECK(inkfeel::tip_down(true, false, true, 0));
    CHECK(inkfeel::tip_down(true, false, false, 5));
    CHECK(!inkfeel::tip_down(true, false, false, 0));   // hovering
    CHECK(!inkfeel::tip_down(true, true, true, 5));     // the eraser
    CHECK(!inkfeel::tip_down(false, false, true, 5));
    inkfeel::TipState t;
    CHECK(!t.is_down(50));
    t.report(true, 1000);
    CHECK(t.is_down(1000) && t.is_down(1000 + inkfeel::kTipHoldMs));
    CHECK(!t.is_down(1001 + inkfeel::kTipHoldMs));   // the reports stopped
    t.report(false, 1010);
    CHECK(!t.is_down(1010));
}

// The message as FeedbackManager sends it: the payload behind the report id.
static std::vector<uint8_t> message(const uint8_t *feedback) {
    std::vector<uint8_t> m(inkfeel::kReportLength, 0);
    m[0] = 0x09;
    memcpy(m.data() + 1, feedback + inkfeel::kPayloadOffset, inkfeel::kPayloadLength);
    return m;
}

static void marks() {
    using namespace inkfeel;
    uint8_t fb[0x350] = {};
    fb[kPayloadOffset] = kHeader0;
    fb[kPayloadOffset + 1] = kHeader1;
    fb[kIndicationOffset] = 3;
    fb[kAttributeOffset] = 0x05;
    fb[kValidityOffset] = 0x52;
    fb[kValidByteOffset] = 0x02;
    uint8_t own[sizeof fb];
    memcpy(own, fb, sizeof fb);

    std::vector<uint8_t> m = message(fb);
    CHECK(is_feedback(m.data(), m.size()) && !says_inking(m.data(), m.size()));
    Marks k;
    k.restore(fb);   // never set: nothing
    CHECK(!memcmp(fb, own, sizeof fb));
    k.set(fb);
    CHECK(k.active);
    m = message(fb);
    CHECK(says_inking(m.data(), m.size()));
    CHECK(m[0x26] == 0x07 && m[0x2b] == 1 && m[0x2f] == 0x52 && m[0x30] == 0x03);
    int changed = 0;
    for (size_t i = 0; i < sizeof fb; i++) changed += fb[i] != own[i];
    CHECK(changed == 3);
    // nothing sent: exactly the library's own values back
    k.restore(fb);
    CHECK(!k.active && !memcmp(fb, own, sizeof fb));
    // sent: the library cleared the bitmap, it stays cleared
    k.set(fb);
    fb[kValidityOffset] = fb[kValidByteOffset] = 0;
    k.restore(fb);
    CHECK(fb[kValidityOffset] == 0 && fb[kValidByteOffset] == 0 && fb[kIndicationOffset] == 3);
    // the library's own bits stay, and what it wrote meanwhile
    fb[kAttributeOffset] = 0x02;
    fb[kValidByteOffset] = 0x03;
    k.set(fb);
    fb[kIndicationOffset] = 2;
    k.restore(fb);
    CHECK(fb[kAttributeOffset] == 0x02 && fb[kValidByteOffset] == 0x03 &&
          fb[kIndicationOffset] == 2);

    m[1] = 0;
    CHECK(!is_feedback(m.data(), m.size()));
    CHECK(!is_feedback(nullptr, kReportLength));
    const uint8_t small[2] = { 0x05, 0x01 };
    CHECK(!is_feedback(small, sizeof small) && !says_inking(small, sizeof small));
}

static void silence() {
    inkfeel::Silence s;
    for (unsigned i = 0; i < inkfeel::Silence::kFrames; i++) CHECK(!s.too_long(true, true));
    for (int i = 0; i < 1000; i++) CHECK(!s.too_long(true, false));   // not writing
    CHECK(s.too_long(true, true));
    s.sent();
    CHECK(!s.too_long(true, true));
    for (int i = 0; i < 1000; i++) CHECK(!s.too_long(false, true));   // switched off
}

static void conf() {
    using inkfeel::conf_on;
    CHECK(conf_on(""));
    CHECK(conf_on("palm_rejection = both\n"));
    CHECK(!conf_on("writing_feel = off\nfeel_strength = 50\n"));
    for (const char *feel : { "ink", "pencil", "marker", "chisel", "brush" })
        CHECK(conf_on((std::string("writing_feel = ") + feel).c_str()));
    CHECK(conf_on("palm_rejection = off\n  writing_feel=ink # comment\n"));
    CHECK(conf_on("# writing_feel = off\n"));
    CHECK(!conf_on("writing_feel = off\nwriting_feel = loud\nwriting_feel = ink pen\nwriting_feel =\n"));
    CHECK(conf_on("writing_feel = loud\n"));
    // the last valid line counts, as in duo2-pend
    CHECK(!conf_on("writing_feel = ink\nwriting_feel = off\n"));
    CHECK(conf_on("writing_feel = off\nwriting_feel = brush\nwriting_feel = loud\n"));
}

static int real_library(const char *path) {
    std::vector<uint8_t> f;
    if (FILE *in = fopen(path, "rb")) {
        uint8_t buf[65536];
        size_t n;
        while ((n = fread(buf, 1, sizeof buf, in)) > 0) f.insert(f.end(), buf, buf + n);
        fclose(in);
    }
    const Elf64_Ehdr *eh = reinterpret_cast<const Elf64_Ehdr *>(f.data());
    if (f.size() < sizeof *eh || memcmp(eh->e_ident, ELFMAG, SELFMAG) ||
        eh->e_machine != EM_AARCH64) {
        fprintf(stderr, "%s: not an AArch64 library\n", path);
        return 1;
    }
    const Elf64_Shdr *sh = reinterpret_cast<const Elf64_Shdr *>(f.data() + eh->e_shoff);
    const Elf64_Phdr *ph = reinterpret_cast<const Elf64_Phdr *>(f.data() + eh->e_phoff);
    auto lookup = [&](const char *symbol) -> const void * {
        for (int i = 0; i < eh->e_shnum; i++) {
            if (sh[i].sh_type != SHT_DYNSYM) continue;
            const char *names =
                reinterpret_cast<const char *>(f.data() + sh[sh[i].sh_link].sh_offset);
            const Elf64_Sym *sym = reinterpret_cast<const Elf64_Sym *>(f.data() + sh[i].sh_offset);
            for (size_t k = 0; k < sh[i].sh_size / sizeof *sym; k++) {
                if (!sym[k].st_shndx || strcmp(names + sym[k].st_name, symbol)) continue;
                for (int p = 0; p < eh->e_phnum; p++)
                    if (ph[p].p_type == PT_LOAD && sym[k].st_value >= ph[p].p_vaddr &&
                        sym[k].st_value < ph[p].p_vaddr + ph[p].p_memsz)
                        return f.data() + (sym[k].st_value - ph[p].p_vaddr + ph[p].p_offset);
            }
        }
        return nullptr;
    };
    const char *bad = inkfeel::layout_check(lookup);
    for (const char *s : { inkfeel::kPenManager, inkfeel::kPenManagerGuard, inkfeel::kFeedback,
                           inkfeel::kFeedbackGuard })
        if (!bad && !lookup(s)) bad = s;
    printf("%s: %s%s\n", path, bad ? "NOT the build inkfeel.h was made for: " : "all checks hold",
           bad ? bad : "");
    return bad ? 1 : 0;
}

int main(int argc, char **argv) {
    if (argc > 1) return real_library(argv[1]);
    layout();
    mask();
    tip();
    marks();
    silence();
    conf();
    if (failures) return 1;
    printf("inkfeel: all tests passed\n");
    return 0;
}
