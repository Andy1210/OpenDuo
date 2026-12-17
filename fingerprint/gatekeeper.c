// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * gatekeeper: fpcrel authorises an enrolment with a 69-byte hardware auth
 * token (HAT) whose HMAC is made with the auth-token key that keymaster64
 * shares with it, and whose challenge is fpcrel's own pre-enrol challenge.
 * Gatekeeper inside keymaster64 is what makes such a token: verify(uid,
 * challenge, handle, password). This file drives it the way the stock HAL
 * does on Android (commands and CBOR fields as read from its code; see
 * fingerprint/README.md). keymaster64 is a legacy QSEE application, reached
 * through the kernel's fpc1020_tee (FPC1020_IOC_GATEKEEPER), which passes
 * only these three commands for GK_UID and serves TrustZone's RPMB listener
 * while one runs.
 *
 * OpenDuo's choices (owner's decision, 2026-12-16):
 * - ONE synthetic gatekeeper uid, GK_UID, far from anything Android uses
 *   (users 0.., the synthetic-password uids 100000 + user). Never uid 0.
 * - Only enroll, verify and delete_user are sent, and only for GK_UID. The
 *   global delete-all-users command is not even defined here.
 * - The password is a random 32-byte secret made once, root's alone (0600) in
 *   the fingerprint state directory, next to gatekeeper's handle for it. It
 *   is not a user's password: in OpenDuo's model adding a fingerprint is
 *   authorised by the lock screen's PIN, which root checks before it enrols
 *   (duo-lock-helper fingerprint-enrol; polkit lets the user only verify),
 *   and the HAT only lets fpcrel save the template it just captured.
 * - When gatekeeper no longer knows the uid (Android's first boot after a
 *   factory reset deletes every user), verify is refused: the uid is
 *   enrolled again with the same secret.
 * Gatekeeper keeps its record for GK_UID in TrustZone's RPMB storage (the
 * kernel moves the frames). Nothing secret (password, handle, HAT) is ever
 * logged.
 */
#include "gatekeeper.h"

#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define GK_UID 0x4f440001u /* "OD" 1: OpenDuo's one gatekeeper uid */
#define GK_SECRET "gatekeeper.secret"
#define GK_HANDLE "gatekeeper.handle"
#define GK_SECRET_LEN 32
#define GK_HANDLE_MAX 256
#define KM_REQ_MAX 508 /* FPC1020_GK_REQ_MAX less the command word */
#define KM_RSP_LEN 1024

/* The kernel's uapi/misc/fpc1020_tee.h. */
#define FPC1020_IOC_MAGIC 0xB9
struct fpc1020_gatekeeper {
    uint32_t req_len;
    uint32_t reserved;
    uint8_t req[4 + KM_REQ_MAX];
    uint8_t rsp[KM_RSP_LEN];
};
#define FPC1020_IOC_GATEKEEPER _IOWR(FPC1020_IOC_MAGIC, 0x04, struct fpc1020_gatekeeper)

/* keymaster64's gatekeeper commands (the CBOR set). */
enum {
    GK_ENROLL = 0x21001,
    GK_VERIFY = 0x21002,
    GK_DELETE_USER = 0x21003,
};

/* The CBOR map keys of those commands. */
enum {
    K_UID = 3,
    K_CHALLENGE = 4,
    K_CURRENT_HANDLE = 5,
    K_HANDLE = 6, /* the enrolled handle: enroll's answer, verify's input */
    K_CURRENT_PASSWORD = 7,
    K_DESIRED_PASSWORD = 8,
    K_PASSWORD = 9,
    K_VERSION = 0xb,
    K_USER_ID = 0xc,
    K_AUTHENTICATOR_ID = 0xd,
    K_AUTHENTICATOR_TYPE = 0xe,
    K_TIMESTAMP = 0xf,
    K_HMAC = 0x10,
    K_MAX = 0x11,
};

static void log_line(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void log_line(const char *fmt, ...) {
    struct timespec ts;
    va_list ap;

    clock_gettime(CLOCK_MONOTONIC, &ts);
    printf("[%5ld.%03ld] gatekeeper: ", (long)ts.tv_sec % 100000, ts.tv_nsec / 1000000);
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
}

/* ---- A minimal CBOR writer and map reader ---------------------------------- */

struct cbor_out {
    uint8_t *p;
    size_t len, cap;
    int err;
};

static void cbor_head(struct cbor_out *c, unsigned major, uint64_t v) {
    uint8_t h[9];
    size_t n, i;

    if (v < 24) {
        h[0] = major << 5 | v;
        n = 1;
    } else {
        n = v <= 0xff ? 1 : v <= 0xffff ? 2 : v <= 0xffffffffu ? 4 : 8;
        h[0] = major << 5 | (n == 1 ? 24 : n == 2 ? 25 : n == 4 ? 26 : 27);
        for (i = 0; i < n; i++) h[1 + i] = v >> (8 * (n - 1 - i));
        n++;
    }
    if (c->len + n > c->cap) {
        c->err = 1;
        return;
    }
    memcpy(c->p + c->len, h, n);
    c->len += n;
}

static void cbor_uint(struct cbor_out *c, unsigned key, uint64_t v) {
    cbor_head(c, 0, key);
    cbor_head(c, 0, v);
}

static void cbor_bytes(struct cbor_out *c, unsigned key, const uint8_t *d, size_t n) {
    cbor_head(c, 0, key);
    cbor_head(c, 2, n);
    if (c->len + n > c->cap) {
        c->err = 1;
        return;
    }
    memcpy(c->p + c->len, d, n);
    c->len += n;
}

/* One map value: an unsigned integer or a byte string. */
struct cbor_val {
    int present, is_bytes;
    uint64_t u;
    const uint8_t *d;
    size_t n;
};

static int cbor_read_head(const uint8_t *p, size_t len, size_t *pos, unsigned *major, uint64_t *v) {
    unsigned ai, n, i;

    if (*pos >= len) return -1;
    *major = p[*pos] >> 5;
    ai = p[*pos] & 0x1f;
    (*pos)++;
    if (ai < 24) {
        *v = ai;
        return 0;
    }
    if (ai > 27) return -1;
    n = 1u << (ai - 24);
    if (len - *pos < n) return -1;
    for (*v = 0, i = 0; i < n; i++) *v = *v << 8 | p[(*pos)++];
    return 0;
}

/* Read a map of small unsigned keys into vals[key]; other keys are skipped
 * when their values are integers, strings or simple values. */
static int cbor_read_map(const uint8_t *p, size_t len, struct cbor_val *vals, unsigned nvals) {
    size_t pos = 0;
    unsigned major, kmajor;
    uint64_t count, key, v, i;

    memset(vals, 0, nvals * sizeof(*vals));
    if (cbor_read_head(p, len, &pos, &major, &count) || major != 5) return -1;
    for (i = 0; i < count; i++) {
        if (cbor_read_head(p, len, &pos, &kmajor, &key) || kmajor != 0) return -1;
        if (cbor_read_head(p, len, &pos, &major, &v)) return -1;
        if (major == 2 || major == 3) {
            if (v > len - pos) return -1;
            if (major == 2 && key < nvals) {
                vals[key].present = vals[key].is_bytes = 1;
                vals[key].d = p + pos;
                vals[key].n = v;
            }
            pos += v;
        } else if (major == 0 || major == 1 || major == 7) {
            if (major == 0 && key < nvals) {
                vals[key].present = 1;
                vals[key].u = v;
            }
        } else
            return -1; /* nested arrays, maps or tags: not in these answers */
    }
    return 0;
}

/* Which keys an answer holds (never their values): for diagnosis. */
static void log_keys(const char *what, const struct cbor_val *v) {
    char text[128];
    size_t n = 0;
    unsigned k;

    for (k = 0; k < K_MAX && n < sizeof(text) - 8; k++)
        if (v[k].present)
            n += snprintf(text + n, sizeof(text) - n, " %u%s", k, v[k].is_bytes ? "b" : "");
    text[n] = 0;
    log_line("%s answer: keys%s\n", what, n ? text : " (none)");
}

/* ---- keymaster64 ----------------------------------------------------------- */

/* km_call's answers besides keymaster's own status. */
#define KM_NO_ANSWER INT32_MIN       /* nothing reached keymaster64, or no answer */
#define KM_BAD_ANSWER (INT32_MIN + 1) /* an answer without what it must hold */

/* The one exchange buffer: cleared after every command (km_clear). */
static struct fpc1020_gatekeeper km_io;

static void km_clear(void) { memset(&km_io, 0, sizeof(km_io)); }

/*
 * One command through the kernel: { u32 command, CBOR } in, { s32 status,
 * u32 length, CBOR } out. Returns keymaster's status (0 = ok) or
 * KM_NO_ANSWER; *cbor and *cbor_len point into km_io until km_clear().
 */
static int km_call(int sensor, uint32_t cmd, const struct cbor_out *in, const uint8_t **cbor,
                   size_t *cbor_len) {
    uint32_t len;
    int32_t status;

    if (in->err || in->len > KM_REQ_MAX) return KM_NO_ANSWER;
    km_clear();
    km_io.req_len = 4 + in->len;
    memcpy(km_io.req, &cmd, 4);
    memcpy(km_io.req + 4, in->p, in->len);
    if (ioctl(sensor, FPC1020_IOC_GATEKEEPER, &km_io)) {
        log_line("0x%x: %s\n", cmd, strerror(errno));
        km_clear();
        return KM_NO_ANSWER;
    }
    memset(km_io.req, 0, sizeof(km_io.req));
    memcpy(&status, km_io.rsp, 4);
    memcpy(&len, km_io.rsp + 4, 4);
    if (len > KM_RSP_LEN - 8) len = 0;
    *cbor = km_io.rsp + 8;
    *cbor_len = len;
    return status;
}

/* ---- The secret and the handle (root's files in the state directory) ------- */

static int read_file(int dirfd, const char *name, uint8_t *buf, size_t max, size_t *len) {
    struct stat st;
    ssize_t n;
    int fd = openat(dirfd, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);

    *len = 0;
    if (fd < 0) return errno == ENOENT ? 1 : -1;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != 0 || (st.st_mode & 077) ||
        st.st_size <= 0 || (size_t)st.st_size > max) {
        close(fd);
        log_line("%s: not root's 0600 file of the expected size\n", name);
        return -1;
    }
    n = read(fd, buf, st.st_size);
    close(fd);
    if (n != st.st_size) return -1;
    *len = n;
    return 0;
}

static int write_file(int dirfd, const char *name, const uint8_t *data, size_t len) {
    char tmp[64];
    ssize_t n;
    int fd;

    snprintf(tmp, sizeof(tmp), ".%s.tmp", name);
    unlinkat(dirfd, tmp, 0);
    fd = openat(dirfd, tmp, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return -1;
    n = write(fd, data, len);
    if (n == (ssize_t)len) n = fsync(fd);
    close(fd);
    if (n < 0 || renameat(dirfd, tmp, dirfd, name)) {
        unlinkat(dirfd, tmp, 0);
        return -1;
    }
    fsync(dirfd);
    return 0;
}

/* The secret: made once (getrandom), then read back. */
static int secret_get(int dirfd, uint8_t secret[GK_SECRET_LEN]) {
    size_t len;
    int r = read_file(dirfd, GK_SECRET, secret, GK_SECRET_LEN, &len);

    if (r == 0 && len == GK_SECRET_LEN) return 0;
    if (r < 0 || len) return -1;
    /* No secret yet: any handle left over belongs to a lost password. */
    unlinkat(dirfd, GK_HANDLE, 0);
    if (getrandom(secret, GK_SECRET_LEN, 0) != GK_SECRET_LEN) return -1;
    if (write_file(dirfd, GK_SECRET, secret, GK_SECRET_LEN)) return -1;
    log_line("a new %d-byte secret made (root's, 0600)\n", GK_SECRET_LEN);
    return 0;
}

/* ---- enroll, verify, delete_user ------------------------------------------- */

static int gk_enroll(int sensor, int dirfd, const uint8_t *secret) {
    uint8_t buf[KM_REQ_MAX];
    struct cbor_out c = { buf, 0, sizeof(buf), 0 };
    struct cbor_val v[K_MAX];
    const uint8_t *cbor;
    size_t cbor_len;
    int st;

    cbor_head(&c, 5, 2);
    cbor_uint(&c, K_UID, GK_UID);
    cbor_bytes(&c, K_DESIRED_PASSWORD, secret, GK_SECRET_LEN);
    st = km_call(sensor, GK_ENROLL, &c, &cbor, &cbor_len);
    memset(buf, 0, sizeof(buf));
    if (!st && (cbor_read_map(cbor, cbor_len, v, K_MAX) || !v[K_HANDLE].is_bytes ||
                !v[K_HANDLE].n || v[K_HANDLE].n > GK_HANDLE_MAX)) {
        log_keys("enroll", v);
        st = KM_BAD_ANSWER;
    }
    if (!st && write_file(dirfd, GK_HANDLE, v[K_HANDLE].d, v[K_HANDLE].n)) st = KM_BAD_ANSWER;
    log_line("enroll uid 0x%x: status %d%s\n", GK_UID, st, st ? "" : ", handle stored");
    km_clear();
    memset(v, 0, sizeof(v));
    return st;
}

static void put_le(uint8_t *p, uint64_t v, unsigned n) {
    unsigned i;

    for (i = 0; i < n; i++) p[i] = v >> (8 * i);
}

/*
 * verify -> the HAT, laid out as hw_auth_token_t (69 bytes): version,
 * challenge, user id (the SID), authenticator id, authenticator type,
 * timestamp, HMAC. The stock HAL stores each field as the TA hands it over,
 * little-endian, without byte swaps; so does this.
 */
static int gk_verify(int sensor, const uint8_t *handle, size_t handle_len, const uint8_t *secret,
                     uint64_t challenge, uint8_t hat[GK_HAT_LEN]) {
    uint8_t buf[KM_REQ_MAX];
    struct cbor_out c = { buf, 0, sizeof(buf), 0 };
    struct cbor_val v[K_MAX];
    const uint8_t *cbor;
    size_t cbor_len;
    int st;

    cbor_head(&c, 5, 4);
    cbor_uint(&c, K_UID, GK_UID);
    cbor_uint(&c, K_CHALLENGE, challenge);
    cbor_bytes(&c, K_HANDLE, handle, handle_len);
    cbor_bytes(&c, K_PASSWORD, secret, GK_SECRET_LEN);
    st = km_call(sensor, GK_VERIFY, &c, &cbor, &cbor_len);
    memset(buf, 0, sizeof(buf));
    if (!st && (cbor_read_map(cbor, cbor_len, v, K_MAX) || !v[K_HMAC].is_bytes ||
                v[K_HMAC].n != 32 || !v[K_CHALLENGE].present || v[K_CHALLENGE].u != challenge ||
                !v[K_USER_ID].present || v[K_VERSION].u > 0xff)) {
        log_keys("verify", v);
        st = KM_BAD_ANSWER;
    }
    if (!st) {
        memset(hat, 0, GK_HAT_LEN);
        hat[0] = (uint8_t)v[K_VERSION].u;
        put_le(hat + 1, v[K_CHALLENGE].u, 8);
        put_le(hat + 9, v[K_USER_ID].u, 8);
        put_le(hat + 17, v[K_AUTHENTICATOR_ID].u, 8);
        put_le(hat + 25, v[K_AUTHENTICATOR_TYPE].u, 4);
        put_le(hat + 29, v[K_TIMESTAMP].u, 8);
        memcpy(hat + 37, v[K_HMAC].d, 32);
    }
    log_line("verify uid 0x%x: status %d%s\n", GK_UID, st, st ? "" : ", token made");
    km_clear();
    memset(v, 0, sizeof(v));
    return st;
}

int gk_hat(int sensor, int dirfd, uint64_t challenge, uint8_t hat[GK_HAT_LEN]) {
    uint8_t secret[GK_SECRET_LEN], handle[GK_HANDLE_MAX];
    size_t handle_len = 0;
    int r, st = -1;

    if (dirfd < 0 || secret_get(dirfd, secret)) {
        log_line("no secret: the state directory is not usable\n");
        return -1;
    }
    r = read_file(dirfd, GK_HANDLE, handle, sizeof(handle), &handle_len);
    if (r == 1) {
        if (gk_enroll(sensor, dirfd, secret)) goto out;
        r = read_file(dirfd, GK_HANDLE, handle, sizeof(handle), &handle_len);
    }
    if (r) goto out;
    st = gk_verify(sensor, handle, handle_len, secret, challenge, hat);
    if (st != 0 && st != KM_NO_ANSWER && st != KM_BAD_ANSWER) {
        /*
         * Gatekeeper refused our own secret: its record of the uid is gone
         * or no longer matches the handle (Android's first boot after a
         * factory reset deletes every user). The same uid is enrolled
         * again with the same secret, once, and verified.
         */
        log_line("verify refused: enrolling uid 0x%x again\n", GK_UID);
        if (gk_enroll(sensor, dirfd, secret)) {
            st = -1;
            goto out;
        }
        memset(handle, 0, sizeof(handle));
        if (read_file(dirfd, GK_HANDLE, handle, sizeof(handle), &handle_len)) {
            st = -1;
            goto out;
        }
        st = gk_verify(sensor, handle, handle_len, secret, challenge, hat);
    }
out:
    memset(secret, 0, sizeof(secret));
    memset(handle, 0, sizeof(handle));
    return st ? -1 : 0;
}

int gk_forget(int sensor, int dirfd) {
    uint8_t buf[16];
    struct cbor_out c = { buf, 0, sizeof(buf), 0 };
    const uint8_t *cbor;
    size_t cbor_len;
    int st;

    cbor_head(&c, 5, 1);
    cbor_uint(&c, K_UID, GK_UID);
    st = km_call(sensor, GK_DELETE_USER, &c, &cbor, &cbor_len);
    km_clear();
    if (st == KM_NO_ANSWER) {
        log_line("delete_user uid 0x%x: no answer, the files stay\n", GK_UID);
        return -1;
    }
    /* Any answer: removed now, or not known (any more): either way done. */
    log_line("delete_user uid 0x%x: status %d\n", GK_UID, st);
    unlinkat(dirfd, GK_HANDLE, 0);
    unlinkat(dirfd, GK_SECRET, 0);
    fsync(dirfd);
    return 0;
}
