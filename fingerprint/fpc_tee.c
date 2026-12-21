// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * fpc_tee: the Surface Duo 2's fingerprint reader through FPC's trusted
 * application (TA) "fpcrel" in QTEE, Qualcomm's TrustZone OS, over mainline's
 * qcomtee (/dev/tee0) with libqcomtee of github.com/quic/quic-teec
 * (BSD-3-Clause).
 *
 * This is the reusable engine: QTEE set-up, the sensor, capture, enrol (with
 * the gatekeeper token that authorises its save: gatekeeper.c),
 * identify, list, delete, the template database and the file service. It
 * reports what the finger must do through an event callback (fpc_tee.h), which
 * duo2-fingerprintd turns into CLI lines and the planned libfprint driver
 * turns into FpDeviceRetry / FpDeviceError and fprintd's EnrollStatus. The
 * command layout is the stock HAL's as read from its code (fingerprint/README.md).
 *
 * TA_DIR holds the TA as the phone's modem partition has it (fpcrel.mdt and
 * fpcrel.b00 ...; read-only with mcopy, see README.md): it is joined here,
 * never shipped. /dev/fpc1020 is the kernel's fpc1020_tee driver (power,
 * reset, interrupt, keymaster64's auth-token key and gatekeeper, with
 * TrustZone's RPMB listener). fs_dir, root's alone,
 * is the state directory: the template database, gatekeeper's secret and
 * handle, and (with --fs) in its subdirectory ta-files the file service
 * (listener 0xa), O_NOFOLLOW, never Android's secure-file-system paths;
 * requests are logged by name and size, never by content. Fingerprint data (images, templates) and the gatekeeper
 * secret, handle and token never leave the phone and are never logged.
 */
#include "fpc_tee.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/ioctl.h>
#include <linux/tee.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/eventfd.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include <qcomtee_object.h>
#include <qcomtee_object_types.h>

#include "gatekeeper.h"

#define DEV_TEE "/dev/tee0"
#define DEV_SENSOR "/dev/fpc1020"
#define FS_DIR "/var/lib/duo2-fingerprint"
#define TA_NAME "fpcrel"

/* FS_DIR is the default; the enrol/identify/list/delete commands take it as an
 * argument (never a symlinked or non-root path: fs_register checks it). */
static const char *fs_dir = FS_DIR;

/* The kernel's uapi/misc/fpc1020_tee.h. */
#define FPC1020_IOC_MAGIC 0xB9
#define FPC1020_IOC_RESET _IOR(FPC1020_IOC_MAGIC, 0x01, uint32_t)
#define FPC1020_IOC_IRQ_LEVEL _IOR(FPC1020_IOC_MAGIC, 0x02, uint32_t)
#define FPC1020_AUTH_KEY_MAX 1024
struct fpc1020_auth_key {
    int32_t status;
    uint32_t len;
    uint8_t data[FPC1020_AUTH_KEY_MAX];
};
#define FPC1020_IOC_AUTH_KEY _IOR(FPC1020_IOC_MAGIC, 0x03, struct fpc1020_auth_key)

/* Command targets of the TA and the commands used here. */
enum {
    TGT_HW_AUTH = 3, /* 2 pre-enrol challenge, 3 authorize-enrol (a gatekeeper
                        HAT), 5 the auth-token key; 6 the token-validation
                        switch is NOT used (see README) */
    TGT_DB = 4,      /* the template database transfer host<->TA, in chunks:
                        6 the size it would send, 14 open (mode 0 TA->host,
                        1 host->TA), 15 close, 16 read a chunk, 17 write one */
    TGT_SENSOR = 10, /* 0 init, 3 arm finger detection, 4 capture, 5 sleep,
                        6 OTP info, 0xb check the interrupt */
    TGT_BIO = 11,    /* 0 init, 1/2/3 begin/step/end enrol, 4 identify, 5 update
                        template, 7 load an empty db, 8 the finger ids, 9
                        delete template, 10 set the group id, 19 load instance
                        data (6 and 12-18 are not commands of the release TA) */
    TGT_INFO = 12,   /* 1 build info */
};

/* The database, group and finger ids are the host's, never fingerprint data. */
#define DB_NAME "templates.db"
#define DB_GID 0
#define DB_MAX_TEMPLATES 25

/* The file-service listener (fs_register): its callback object first, its
 * request buffer, and the files it serves, in FS_SUBDIR of the state
 * directory (apart from the database and gatekeeper's files). */
#define FS_MAX_FDS 16
#define FS_SUBDIR "ta-files"
struct fs_listener {
    struct qcomtee_object object;
    struct qcomtee_object *mem; /* our reference to the request buffer */
    uint8_t *buf;
    int dirfd, last_errno;
    int fds[FS_MAX_FDS];
};

/*
 * The QTEE session: one per process, opened by the first fpc_tee_open() and
 * kept until the process ends: the root object (/dev/tee0 and its
 * supplicant thread), the client environment, the app loader and, once
 * asked for, the file-service listener. Each open loads and unloads only
 * the TA. A callback object handed to QTEE (the credentials, the file
 * service) holds a reference on the root that QTEE gives back only when
 * the process's tee context ends, so a root opened per open was never
 * released: every Claim / Release in fprintd left a /dev/tee0 descriptor
 * and a blocked supplicant thread behind (fixed 2026-12-17).
 */
static struct {
    pthread_mutex_t lock;
    struct qcomtee_object *root, *env, *loader;
    struct fs_listener *fs; /* registered for good, never freed */
} qtee = { .lock = PTHREAD_MUTEX_INITIALIZER };

/* fpc_tee_set_log(): where the log lines go; stdout when unset. */
static void (*log_fn)(const char *line);

void fpc_tee_set_log(void (*fn)(const char *line)) { log_fn = fn; }

__attribute__((format(printf, 1, 2))) static void say(const char *fmt, ...) {
    char line[512];
    va_list ap;
    size_t n;
    struct timespec ts;

    va_start(ap, fmt);
    vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);
    n = strlen(line);
    if (n && line[n - 1] == '\n') line[n - 1] = 0;
    if (log_fn) {
        log_fn(line);
        return;
    }
    clock_gettime(CLOCK_MONOTONIC, &ts);
    printf("[%5ld.%03ld] %s\n", (long)ts.tv_sec % 100000, ts.tv_nsec / 1000000, line);
}

/* ---- QTEE ---------------------------------------------------------------- */

static int tee_call(int fd, unsigned long op, ...) {
    va_list ap;
    void *arg;
    int ret;

    va_start(ap, op);
    arg = va_arg(ap, void *);
    va_end(ap);
    pthread_setcanceltype(PTHREAD_CANCEL_ASYNCHRONOUS, NULL);
    ret = ioctl(fd, op, arg);
    pthread_setcanceltype(PTHREAD_CANCEL_DEFERRED, NULL);
    return ret;
}

/* Callbacks from QTEE (credentials, the file service) run on this thread. */
struct supplicant {
    pthread_t thread;
    struct qcomtee_object *root;
};

static void *supplicant_worker(void *arg) {
    struct supplicant *sup = arg;

    for (;;) {
        pthread_testcancel();
        if (qcomtee_object_process_one(sup->root)) break;
    }
    return NULL;
}

static void supplicant_release(void *arg) {
    struct supplicant *sup = arg;

    if (sup->thread) {
        pthread_cancel(sup->thread);
        pthread_join(sup->thread, NULL);
    }
    free(sup);
}

struct fpc_tee {
    struct qcomtee_object *root, *env, *loader; /* the session's (qtee) */
    struct qcomtee_object *app;
    struct qcomtee_object *shared; /* the HAL's one shared buffer */
    struct qcomtee_object *dbmem;  /* the database transfer's own, as the HAL's */
    int sensor;                    /* /dev/fpc1020 */
    int dirfd;                     /* the state directory, or -1 */
    int ta_failed;                 /* the last ta_send() got no answer from the TA */
    int cancel_fd;                 /* an eventfd: fpc_tee_cancel() */
    fpc_event_cb cb;               /* what the finger must do (fpc_tee.h) */
    void *cb_user;
    /* The TA holds exactly the stored file's database (db_load skips the
     * push), and how many fingers it has; cleared before anything that may
     * change the TA's copy, set again once the file matches it. */
    int db_loaded, db_count;
    /* The last capture of an identify had a finger on the sensor: the next
     * one waits for it to go up first (a resting finger is not read twice). */
    int need_lift;
    int identify_open; /* an 11/4 the TA has not finished (11/5 not run yet) */
};

/* The stable event names (used by the CLI and the README mapping table). */
const char *fpc_event_name(fpc_event ev) {
    switch (ev) {
        case FPC_CAPTURE_GOOD: return "capture-good";
        case FPC_RETRY_INSUFFICIENT: return "retry-insufficient";
        case FPC_RETRY_PARTIAL: return "retry-partial";
        case FPC_RETRY_TOO_FAST: return "retry-too-fast";
        case FPC_RETRY_IMAGER_DIRTY: return "retry-imager-dirty";
        case FPC_RETRY_TRY_AGAIN: return "retry-try-again";
        case FPC_WAIT_FINGER_UP: return "wait-finger-up";
        case FPC_ENROL_PROGRESS: return "enrol-progress";
        case FPC_ENROL_DONE: return "enrol-done";
        case FPC_MATCH: return "match";
        case FPC_NO_MATCH: return "no-match";
        case FPC_TIMEOUT: return "timeout";
        case FPC_ERROR_HW: return "error-hardware";
        case FPC_ERROR_NO_SPACE: return "error-no-space";
        case FPC_ERROR_AUTH_REQUIRED: return "error-auth-required";
        case FPC_FINGER_NEEDED: return "finger-needed";
        case FPC_FINGER_DOWN: return "finger-down";
    }
    return "?";
}

static void emit(struct fpc_tee *fp, fpc_event ev, int remaining, uint32_t finger_id) {
    if (fp->cb) fp->cb(fp->cb_user, ev, remaining, finger_id);
}

/* fpc_tee_cancel() was called (and not cleared since). */
static int cancelled(struct fpc_tee *fp) {
    struct pollfd p = { .fd = fp->cancel_fd, .events = POLLIN };

    return fp->cancel_fd >= 0 && poll(&p, 1, 0) > 0;
}

void fpc_tee_cancel(struct fpc_tee *fp) {
    uint64_t one = 1;

    if (fp->cancel_fd < 0 || write(fp->cancel_fd, &one, sizeof(one)) != sizeof(one))
        say("cancel: %s\n", strerror(errno));
}

void fpc_tee_cancel_clear(struct fpc_tee *fp) {
    uint64_t v;

    while (fp->cancel_fd >= 0 && read(fp->cancel_fd, &v, sizeof(v)) > 0);
}

/* The session (qtee), opened once; the caller holds qtee.lock. */
static int session_open(void) {
    struct supplicant *sup;
    struct qcomtee_object *root, *creds;
    struct qcomtee_param p[2];
    qcomtee_result_t result = 0;
    uint32_t uid = 122; /* IQSEEComCompatAppLoader */

    if (qtee.loader) return 0;
    if (!qtee.root) {
        sup = calloc(1, sizeof(*sup));
        if (!sup) return -1;
        root = qcomtee_object_root_init(DEV_TEE, tee_call, supplicant_release, sup);
        if (root == QCOMTEE_OBJECT_NULL) {
            say("%s: %s\n", DEV_TEE, strerror(errno));
            free(sup);
            return -1;
        }
        sup->root = root;
        if (pthread_create(&sup->thread, NULL, supplicant_worker, sup)) {
            sup->thread = 0;
            qcomtee_object_refs_dec(root);
            return -1;
        }
        qtee.root = root;
    }
    /* A step that fails is tried again at the next open; the root stays. */
    if (!qtee.env) {
        if (qcomtee_object_credentials_init(qtee.root, &creds)) return -1;
        p[0].attr = QCOMTEE_OBJREF_INPUT;
        p[0].object = creds;
        p[1].attr = QCOMTEE_OBJREF_OUTPUT;
        /* 2 is IClientEnv_OP_registerAsClient. */
        if (qcomtee_object_invoke(qtee.root, 2, p, 2, &result) || result) {
            say("client env: result %d\n", result);
            return -1;
        }
        qtee.env = p[1].object;
    }
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = &uid;
    p[0].ubuf.size = sizeof(uid);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    result = 0;
    /* 0 is IClientEnv_OP_open. */
    if (qcomtee_object_invoke(qtee.env, 0, p, 2, &result) || result) {
        say("app loader: result %d\n", result);
        return -1;
    }
    qtee.loader = p[1].object;
    say("QTEE session opened (kept for this process)\n");
    return 0;
}

static int tee_open(struct fpc_tee *fp) {
    int r;

    pthread_mutex_lock(&qtee.lock);
    r = session_open();
    fp->root = qtee.root;
    fp->env = qtee.env;
    fp->loader = qtee.loader;
    pthread_mutex_unlock(&qtee.lock);
    if (r) return -1;
    if (qcomtee_memory_object_alloc(4096, fp->root, &fp->shared)) {
        fp->shared = NULL;
        return -1;
    }
    return 0;
}

/*
 * Join the TA's split image (NAME.mdt: the ELF header and program headers;
 * NAME.bNN: segment NN) into the one ELF the loader takes: every segment at
 * its file offset, as linux-msm's pil-squasher does.
 */
static void *ta_join(const char *dir, size_t *size) {
    char path[512];
    uint8_t hdr[4096], *img = NULL;
    size_t n, end = 0;
    uint64_t phoff;
    uint16_t phentsize, phnum, i;
    FILE *f;

    snprintf(path, sizeof(path), "%s/%s.mdt", dir, TA_NAME);
    f = fopen(path, "rb");
    if (!f) goto fail;
    n = fread(hdr, 1, sizeof(hdr), f);
    fclose(f);
    if (n < 64 || memcmp(hdr, "\177ELF\2", 5)) goto fail;
    memcpy(&phoff, hdr + 0x20, 8);
    memcpy(&phentsize, hdr + 0x36, 2);
    memcpy(&phnum, hdr + 0x38, 2);
    if (phentsize < 56 || phoff + (uint64_t)phnum * phentsize > n) goto fail;
    for (i = 0; i < phnum; i++) {
        const uint8_t *ph = hdr + phoff + (size_t)i * phentsize;
        uint64_t off, filesz;
        uint8_t *grown;
        struct stat st;

        memcpy(&off, ph + 8, 8);
        memcpy(&filesz, ph + 32, 8);
        if (!filesz) continue;
        if (off + filesz > (64u << 20)) goto fail;
        snprintf(path, sizeof(path), "%s/%s.b%02u", dir, TA_NAME, i);
        f = fopen(path, "rb");
        if (!f || fstat(fileno(f), &st) || (uint64_t)st.st_size != filesz) {
            if (f) fclose(f);
            goto fail;
        }
        if (off + filesz > end) {
            grown = realloc(img, off + filesz);
            if (!grown) {
                fclose(f);
                goto fail;
            }
            memset(grown + end, 0, off + filesz - end);
            img = grown;
            end = off + filesz;
        }
        n = fread(img + off, 1, filesz, f);
        fclose(f);
        if (n != filesz) goto fail;
    }
    *size = end;
    return img;
fail:
    say("%s: cannot join the TA (%s)\n", path, errno ? strerror(errno) : "bad image");
    free(img);
    return NULL;
}

static int ta_load(struct fpc_tee *fp, const char *dir) {
    struct qcomtee_param p[4];
    qcomtee_result_t result = 0;
    char dist[64] = { 0 };
    size_t size;
    void *elf;
    int ret;

    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = (void *)TA_NAME;
    p[0].ubuf.size = strlen(TA_NAME);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    /* 2 is lookupTA: someone else's copy is never touched. */
    if (!qcomtee_object_invoke(fp->loader, 2, p, 2, &result) && !result) {
        qcomtee_object_refs_dec(p[1].object);
        say("%s is loaded by someone else\n", TA_NAME);
        return -1;
    }
    elf = ta_join(dir, &size);
    if (!elf) return -1;
    result = 0;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = elf;
    p[0].ubuf.size = size;
    p[1].attr = QCOMTEE_UBUF_INPUT;
    p[1].ubuf.addr = (void *)TA_NAME;
    p[1].ubuf.size = strlen(TA_NAME);
    p[2].attr = QCOMTEE_UBUF_OUTPUT;
    p[2].ubuf.addr = dist;
    p[2].ubuf.size = sizeof(dist) - 1;
    p[3].attr = QCOMTEE_OBJREF_OUTPUT;
    /* 1 is loadFromBuffer. */
    ret = qcomtee_object_invoke(fp->loader, 1, p, 4, &result);
    free(elf);
    say("TA %s: %zu bytes, load: %d/%d, name \"%s\"\n", TA_NAME, size, ret, result, dist);
    if (ret || result) return -1;
    fp->app = p[3].object;
    return 0;
}

/*
 * One command, as the HAL's fpc_tac_transfer() sends it: the command in a
 * shared buffer, a 64-byte QSEECom request { u32 size of the shared buffer,
 * u32 its address (QTEE patches it in at offset 4) }; the TA's status is the
 * response's first word. ta_send() sends what is already in MEM (the
 * database transfer builds its chunk there); ta_cmd() copies CMD into the
 * small shared buffer and the answer back into CMD.
 */
static int32_t ta_send(struct fpc_tee *fp, struct qcomtee_object *mem) {
    uint8_t req[64] = { 0 }, rsp[64] = { 0 };
    uint32_t emb = 4, is64 = 1;
    struct qcomtee_param p[10];
    qcomtee_result_t result = 0;
    size_t i;
    int ret;

    *(uint32_t *)req = qcomtee_memory_object_size(mem);
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = req;
    p[0].ubuf.size = sizeof(req);
    p[1].attr = QCOMTEE_UBUF_INPUT;
    p[1].ubuf.addr = rsp;
    p[1].ubuf.size = sizeof(rsp);
    p[2].attr = QCOMTEE_UBUF_INPUT;
    p[2].ubuf.addr = &emb;
    p[2].ubuf.size = sizeof(emb);
    p[3].attr = QCOMTEE_UBUF_INPUT;
    p[3].ubuf.addr = &is64;
    p[3].ubuf.size = sizeof(is64);
    p[4].attr = QCOMTEE_UBUF_OUTPUT;
    p[4].ubuf.addr = req;
    p[4].ubuf.size = sizeof(req);
    p[5].attr = QCOMTEE_UBUF_OUTPUT;
    p[5].ubuf.addr = rsp;
    p[5].ubuf.size = sizeof(rsp);
    p[6].attr = QCOMTEE_OBJREF_INPUT;
    p[6].object = mem;
    for (i = 7; i < 10; i++) {
        p[i].attr = QCOMTEE_OBJREF_INPUT;
        p[i].object = QCOMTEE_OBJECT_NULL;
    }
    /* IQSEEComCompat.sendRequest (op 0). */
    ret = qcomtee_object_invoke(fp->app, 0, p, 10, &result);
    fp->ta_failed = ret || result;
    if (fp->ta_failed) {
        say("sendRequest: ioctl %d, result %d\n", ret, result);
        return -EIO;
    }
    return *(int32_t *)rsp;
}

static int32_t ta_cmd(struct fpc_tee *fp, void *cmd, size_t len) {
    uint8_t *shared = qcomtee_memory_object_addr(fp->shared);
    size_t cap = qcomtee_memory_object_size(fp->shared);
    int32_t st;

    if (len > cap) return -EINVAL;
    memset(shared, 0, cap);
    memcpy(shared, cmd, len);
    st = ta_send(fp, fp->shared);
    memcpy(cmd, shared, len);
    memset(shared, 0, cap);
    return st;
}

/* FPC's status codes: small negatives, or a module and a code in bits 20+. */
static int fpc_code(int32_t s) {
    uint32_t u = (uint32_t)s, mod = (u >> 26) & 0x1f, code = (u >> 20) & 0x3f;

    if (mod == 0 || mod == 0x1f) return s;
    return s <= 0 ? -(int)code : (int)code;
}

static long now_ms(void) {
    struct timespec ts;

    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000L + ts.tv_nsec / 1000000;
}

/* What the TA's sensor module does with each command (read from the TA). */
static const char *sensor_cmd_name(uint32_t cmd) {
    static const char *const names[] = {
        [0] = "init",
        [1] = "check finger up",
        [2] = "arm finger-up detection",
        [3] = "arm finger-down detection",
        [4] = "capture",
        [5] = "sleep",
        [6] = "OTP info",
        [0xb] = "check the interrupt (read and clear)",
    };

    return cmd < sizeof(names) / sizeof(names[0]) && names[cmd] ? names[cmd] : "?";
}

/* As the HAL's sensor_command(): an I/O error gets a reset and one retry. */
static int32_t sensor_cmd(struct fpc_tee *fp, uint32_t cmd, void *arg, size_t arg_len) {
    uint8_t buf[8 + 128] = { 0 };
    uint32_t level = 0;
    long t0 = now_ms();
    int32_t st;
    int try, code;

    if (arg_len > sizeof(buf) - 8) return -EINVAL;
    for (try = 0; try < 2; try++) {
        ((uint32_t *)buf)[0] = TGT_SENSOR;
        ((uint32_t *)buf)[1] = cmd;
        if (arg) memcpy(buf + 8, arg, arg_len);
        st = ta_cmd(fp, buf, 8 + arg_len);
        code = fpc_code(st);
        if (!(code == -17 || code == -14 || code == -13)) break;
        say("10/%u %s: status 0x%08x (%d): reset and retry\n", cmd, sensor_cmd_name(cmd),
            (uint32_t)st, code);
        if (ioctl(fp->sensor, FPC1020_IOC_RESET, &level)) say("reset: %s\n", strerror(errno));
        usleep(10000);
    }
    if (arg) memcpy(arg, buf + 8, arg_len);
    say("10/%u %s: status 0x%08x (%d), %ld ms\n", cmd, sensor_cmd_name(cmd), (uint32_t)st,
        fpc_code(st), now_ms() - t0);
    return st;
}

static int32_t simple_cmd(struct fpc_tee *fp, uint32_t target, uint32_t cmd, const char *what) {
    uint32_t buf[4] = { target, cmd, 0, 0 };
    int32_t st = ta_cmd(fp, buf, sizeof(buf));

    say("%s (%u/%u): status 0x%08x (%d)\n", what, target, cmd, (uint32_t)st, fpc_code(st));
    return st;
}

static int32_t build_info(struct fpc_tee *fp) {
    static uint8_t cmd[0x418];
    char text[121];
    size_t i;
    int32_t st;

    memset(cmd, 0, sizeof(cmd));
    ((uint32_t *)cmd)[0] = TGT_INFO;
    ((uint32_t *)cmd)[1] = 1;
    ((uint32_t *)cmd)[5] = 0x400;
    st = ta_cmd(fp, cmd, sizeof(cmd));
    for (i = 0; i < sizeof(text) - 1 && cmd[24 + i]; i++)
        text[i] = cmd[24 + i] >= 0x20 && cmd[24 + i] < 0x7f ? cmd[24 + i] : '.';
    text[i] = 0;
    say("build info: status %d: %s...\n", st, text);
    return st;
}

/* keymaster64's encapsulated auth-token key (from the kernel) to the TA. */
static int32_t hw_auth_init(struct fpc_tee *fp) {
    static struct fpc1020_auth_key key;
    static uint8_t cmd[12 + FPC1020_AUTH_KEY_MAX];
    int32_t st;

    memset(&key, 0, sizeof(key));
    if (ioctl(fp->sensor, FPC1020_IOC_AUTH_KEY, &key)) {
        say("auth-token key: %s\n", strerror(errno));
        return -EIO;
    }
    say("auth-token key: keymaster status %d, %u bytes\n", key.status, key.len);
    if (key.status || !key.len || key.len > FPC1020_AUTH_KEY_MAX) return -EIO;
    ((uint32_t *)cmd)[0] = TGT_HW_AUTH;
    ((uint32_t *)cmd)[1] = 5;
    ((uint32_t *)cmd)[2] = key.len;
    memcpy(cmd + 12, key.data, key.len);
    st = ta_cmd(fp, cmd, 12 + key.len);
    memset(&key, 0, sizeof(key));
    memset(cmd, 0, sizeof(cmd));
    say("auth-token key to the TA (3/5): status 0x%08x (%d)\n", (uint32_t)st, fpc_code(st));
    return st;
}

/* The sensor's OTP information (read by the TA): only its status is shown. */
static int32_t otp_info(struct fpc_tee *fp) {
    uint8_t info[104] = { 0 };
    int32_t st = sensor_cmd(fp, 6, info, sizeof(info));
    size_t i, used = 0;

    for (i = 0; i < sizeof(info); i++) used += info[i] != 0;
    say("OTP info: %zu of %zu bytes set (not shown: they may identify the part)\n", used,
        sizeof(info));
    memset(info, 0, sizeof(info));
    return st;
}

static int irq_level(struct fpc_tee *fp) {
    uint32_t level = 0;

    return ioctl(fp->sensor, FPC1020_IOC_IRQ_LEVEL, &level) ? -errno : (int)level;
}

/*
 * Wait for the interrupt line to be high, until DEADLINE (now_ms()):
 * 1 = it is, 0 = the deadline passed, -ECANCELED = fpc_tee_cancel(), below 0
 * = an error.
 */
static int irq_wait_high(struct fpc_tee *fp, long deadline) {
    struct pollfd pfd[2] = {
        { .fd = fp->sensor, .events = POLLIN },
        { .fd = fp->cancel_fd, .events = POLLIN },
    };
    uint32_t count;
    long left;
    int level, r;

    for (;;) {
        if (cancelled(fp)) return -ECANCELED;
        level = irq_level(fp);
        if (level != 0) return level < 0 ? level : 1;
        left = deadline - now_ms();
        if (left <= 0) return 0;
        r = poll(pfd, 2, left > 60000 ? 60000 : (int)left);
        if (r < 0) return -errno;
        if (pfd[1].revents) return -ECANCELED;
        if (pfd[0].revents && read(fp->sensor, &count, sizeof(count)) < 0 && errno != EAGAIN)
            return -errno;
    }
}

/*
 * The HAL's fpc_tee_wait_finger_down(): arm (10/3), wait for the interrupt,
 * check it (10/11), arm again after a wake-up without a finger. 1 = a
 * finger, 0 = none by DEADLINE.
 *
 * 10/11 reads the sensor's interrupt register WITH CLEAR: it consumes the
 * finger-down bit. The capture (10/4) qualifies the touch by reading that
 * bit itself, so the HAL never captures after this function (its capture
 * waits with fpc_tee_wait_finger_down_internal(..., 0): arm and interrupt
 * only, finger_down_irq() below); it is the wait-finger test here.
 */
static int wait_finger(struct fpc_tee *fp, long deadline) {
    long t0 = now_ms();
    int32_t st;
    int r;

    for (;;) {
        st = sensor_cmd(fp, 3, NULL, 0);
        if (st) return -EIO;
        say("armed: interrupt line %d\n", irq_level(fp));
        r = irq_wait_high(fp, deadline);
        if (r <= 0) {
            say("no finger within %ld ms (%d)\n", now_ms() - t0, r);
            return r;
        }
        say("interrupt after %ld ms\n", now_ms() - t0);
        st = sensor_cmd(fp, 0xb, NULL, 0);
        if (st < 0) return -EIO;
        if (st > 0) {
            say("finger down\n");
            return 1;
        }
        say("interrupt without a finger: armed again\n");
    }
}

/*
 * The HAL's fpc_tee_wait_finger_lost(): arm finger-up detection (10/2), wait
 * for the interrupt, check it (10/11); a real one is followed by the finger-up
 * check (10/1: above 0 = the finger is off); anything else arms again. With
 * no finger on the sensor the interrupt comes at once. The TA's 10/1 also
 * calibrates finger detection once per session, in its RAM, when the sensor
 * is free (as at every stock authentication). FPC_WAIT_FINGER_UP ("lift your
 * finger") is raised once, only when the finger is still on: no finger-up
 * within FINGER_ON_MS, or a check that finds it on. 1 = finger up, 0 = still
 * on at DEADLINE, below 0 = an error or -ECANCELED.
 */
#define FINGER_ON_MS 300

static int wait_finger_up(struct fpc_tee *fp, long deadline, int *told_p) {
    long t0 = now_ms(), until;
    int32_t st;
    int r, told = *told_p;

    st = sensor_cmd(fp, 2, NULL, 0);
    if (st) return -EIO;
    for (;;) {
        until = told || deadline < t0 + FINGER_ON_MS ? deadline : t0 + FINGER_ON_MS;
        r = irq_wait_high(fp, until);
        if (r == 0 && !told && until < deadline) {
            say("the finger is on the sensor: lift it\n");
            emit(fp, FPC_WAIT_FINGER_UP, 0, 0);
            told = *told_p = 1;
            continue;
        }
        if (r <= 0) {
            say("the finger stayed on for %ld ms (%d)\n", now_ms() - t0, r);
            return r;
        }
        st = sensor_cmd(fp, 0xb, NULL, 0);
        if (st < 0) return -EIO;
        if (st > 0) {
            st = sensor_cmd(fp, 1, NULL, 0);
            if (st < 0) return -EIO;
            if (st > 0) {
                say("finger up (%ld ms)\n", now_ms() - t0);
                return 1;
            }
        }
        if (!told) {
            emit(fp, FPC_WAIT_FINGER_UP, 0, 0);
            told = *told_p = 1;
        }
        st = sensor_cmd(fp, 2, NULL, 0);
        if (st) return -EIO;
    }
}

/* A pause that fpc_tee_cancel() ends: 0, or -ECANCELED. */
static int pause_ms(struct fpc_tee *fp, int ms) {
    struct pollfd pfd = { .fd = fp->cancel_fd, .events = POLLIN };

    if (cancelled(fp)) return -ECANCELED;
    if (poll(&pfd, 1, ms) > 0 || cancelled(fp)) return -ECANCELED;
    return 0;
}

/*
 * The lift between two touches, proved twice. The HAL's finger-up wait
 * (wait_finger_up: 10/2, 10/11, 10/1) alone is not enough on this phone: in
 * the enrolments of 2026-12-16 it reported the finger up within 30 ms while
 * the finger stayed on (10/1 status 1: the TA's coverage check found no
 * finger), the finger-down detection armed right after it (10/3) raised its
 * interrupt at once (the line already high), and one resting touch became
 * two or three enrol steps, ~0.35 s apart. So the finger counts as lifted
 * only when, after that report, the armed finger-down detection stays quiet
 * for FINGER_REST_MS: no finger can come off and land again that fast. An
 * interrupt inside that window whose check (10/11) shows a finger is the
 * same touch: "lift your finger" (once), and the finger-up wait again after
 * a short pause; one without a finger is a stray wake-up and is let pass.
 * 1 = lifted, and the sensor is armed for the next touch (finger-down,
 * quiet); 0 = DEADLINE passed; < 0 = an error or -ECANCELED.
 */
#define FINGER_REST_MS 150
#define FINGER_REST_PAUSE_MS 60

static int wait_lift(struct fpc_tee *fp, long deadline) {
    long armed;
    int32_t st;
    int r, told = 0, again = 0;

    for (;;) {
        r = wait_finger_up(fp, deadline, &told);
        if (r <= 0) return r;
        st = sensor_cmd(fp, 3, NULL, 0);
        if (st) return -EIO;
        armed = now_ms();
        r = irq_wait_high(fp,
                          armed + FINGER_REST_MS < deadline ? armed + FINGER_REST_MS : deadline);
        if (r < 0) return r;
        if (r == 0) {
            if (now_ms() >= deadline) return 0;
            if (again) say("the finger is off now (%d same-touch reports before)\n", again);
            return 1;
        }
        st = sensor_cmd(fp, 0xb, NULL, 0); /* read and clear: is it a finger? */
        if (st < 0) return -EIO;
        if (st == 0) {
            say("a wake-up without a finger %ld ms after arming: armed again\n", now_ms() - armed);
            if (sensor_cmd(fp, 3, NULL, 0)) return -EIO;
            return 1;
        }
        again++;
        say("finger-up reported, but a finger is on the sensor %ld ms after arming: the same "
            "touch, waiting for it to lift\n",
            now_ms() - armed);
        if (!told) {
            emit(fp, FPC_WAIT_FINGER_UP, 0, 0);
            told = 1;
        }
        r = pause_ms(fp, FINGER_REST_PAUSE_MS);
        if (r < 0) return r;
        if (now_ms() >= deadline) return 0;
    }
}

/*
 * The HAL's fpc_tee_wait_finger_down_internal(..., 0), the capture's wait:
 * arm finger-down detection (10/3) and wait for the interrupt, no check: the
 * capture qualifies the touch. 1 = interrupt, 0 = none by DEADLINE. A finger
 * already on the sensor raises it at once (the detection looks at what
 * covers the sensor, as finger-up's does with no finger on it).
 * FPC_FINGER_NEEDED once armed, FPC_FINGER_DOWN at the interrupt: the
 * caller's "touch the sensor" and "reading".
 */
static int finger_down_irq(struct fpc_tee *fp, long deadline, int arm) {
    int32_t st = arm ? sensor_cmd(fp, 3, NULL, 0) : 0;
    int r;

    if (st) return -EIO;
    say("%s: interrupt line %d; waiting for a touch\n", arm ? "armed" : "still armed",
        irq_level(fp));
    emit(fp, FPC_FINGER_NEEDED, 0, 0);
    r = irq_wait_high(fp, deadline);
    if (r > 0) emit(fp, FPC_FINGER_DOWN, 0, 0);
    return r;
}

/* The TA's capture status as the stock HAL reports it to Android. */
static const char *capture_status_name(int32_t st) {
    switch (st) {
        case 0: return "image captured";
        case 1: return "no qualified touch or too little coverage (HAL: insufficient)";
        case 3: return "the finger left (HAL: too fast)";
        case 4: return "status 4 (the HAL's enrolment ends on it)";
        case 7: return "partial (HAL: partial)";
        default: return st < 0 ? "error" : "unknown";
    }
}

/*
 * The HAL's fpc_tee_capture_image(tee, wait for a finger): the finger up
 * first (wait_finger_up; with LIFT_FIRST, which enrolment always asks for,
 * an identify only after a capture that had a finger), then per touch: arm
 * and the interrupt
 * (finger_down_irq), the capture 10/4 with { u8 1 (the TA qualifies the
 * touch: the finger-down bit, then up to 30 ms for enough coverage), u32 0
 * at +4, u32 out at +8, u32 0 at +12 }. Status 1 arms again at once; the
 * HAL stops after 4 tries whose touch came within 500 ms of arming (a
 * slower touch counts as the first again). The sensor sleeps (10/5) after
 * it, whatever the result. 1 = *status is the TA's, 0 = no finger up or no
 * touch by DEADLINE, below 0 = an error. Only the status and the word at +8
 * come out; the image stays in the TA.
 */
static int capture_image(struct fpc_tee *fp, long deadline, int32_t *status, int lift_first) {
    uint8_t arg[16];
    int32_t st = 1;
    int quick = 0, tries = 0, r = 1, armed = 0;
    long t0, waited;

    if (lift_first) r = wait_lift(fp, deadline); /* leaves the sensor armed */
    if (lift_first && r > 0) fp->need_lift = 0, armed = 1;
    while (r > 0) {
        t0 = now_ms();
        r = finger_down_irq(fp, deadline, !armed);
        armed = 0;
        if (r <= 0) {
            say("no touch within %ld ms (%d)\n", now_ms() - t0, r);
            break;
        }
        waited = now_ms() - t0;
        say("interrupt after %ld ms: capture\n", waited);
        memset(arg, 0, sizeof(arg));
        arg[0] = 1;
        st = sensor_cmd(fp, 4, arg, sizeof(arg));
        tries++;
        quick = waited > 500 ? 1 : quick + 1;
        say("capture try %d: status %d: %s; detail word %u\n", tries, st, capture_status_name(st),
            *(uint32_t *)(arg + 8));
        memset(arg, 0, sizeof(arg));
        if (st != 1 || quick >= 4) {
            *status = st;
            r = 1;
            break;
        }
    }
    sensor_cmd(fp, 5, NULL, 0); /* to sleep, as the HAL does after every capture */
    return r;
}

/*
 * The capture loop of the HAL's enrolment and authentication: capture_image()
 * until the TA captures (status 0; LIFT_FIRST for the first round, the later
 * ones always); any other non-negative status is reported
 * as Android's "acquired" (insufficient, too fast, partial) and the next try
 * waits for the finger to go up and come down again. At most TOUCHES rounds
 * within SECONDS. 1 = an image captured, 0 = no finger (FPC_TIMEOUT),
 * -EAGAIN = TOUCHES refused touches (each one's retry event raised),
 * -ECANCELED, other < 0 = an error (FPC_ERROR_HW).
 */
static int capture_rounds(struct fpc_tee *fp, int seconds, int touches, int lift_first) {
    long deadline = now_ms() + seconds * 1000L;
    int32_t st = 0;
    int i, r;

    for (i = 1; i <= touches; i++) {
        lift_first |= i > 1;
        say("round %d of %d: %s\n", i, touches,
            lift_first ? "lift the finger if it is on the sensor, then touch it"
                       : "a finger on the sensor is read at once");
        r = capture_image(fp, deadline, &st, lift_first);
        if (r == 0) {
            emit(fp, FPC_TIMEOUT, 0, 0);
            return 0;
        }
        if (r < 0) {
            if (r != -ECANCELED) emit(fp, FPC_ERROR_HW, 0, 0);
            return r;
        }
        say("round %d: status %d: %s\n", i, st, capture_status_name(st));
        /* The sensor capture statuses, as the HAL turns them into Android
         * "acquired" messages (fingerprint/README.md): 1 insufficient, 3 too
         * fast, 7 partial; 0 a usable image; 4 only inside enrolment. */
        switch (st) {
            case 0: emit(fp, FPC_CAPTURE_GOOD, 0, 0); return 1;
            case 1: emit(fp, FPC_RETRY_INSUFFICIENT, 0, 0); break;
            case 3: emit(fp, FPC_RETRY_TOO_FAST, 0, 0); break;
            case 7: emit(fp, FPC_RETRY_PARTIAL, 0, 0); break;
            default: emit(fp, FPC_ERROR_HW, 0, 0); return -EIO;
        }
    }
    return -EAGAIN;
}

/* ---- The biometry layer and the template database ------------------------ */

/*
 * The template database is the host's: it comes out of the TA already
 * encrypted and is kept in one file in fs_dir (root's, 0600, O_NOFOLLOW). The
 * TA never sees the file; the bytes move over target 4 in chunks, exactly as
 * the stock HAL's fpc_tee_{load,store}_template_db_host do. Fingerprint data
 * is never logged: only sizes and host-side finger ids.
 */

static int32_t bio_cmd(struct fpc_tee *fp, uint32_t cmd, void *arg, size_t arg_len,
                       const char *what) {
    uint8_t buf[8 + 128] = { 0 };
    int32_t st;

    if (arg_len > sizeof(buf) - 8) return -EINVAL;
    ((uint32_t *)buf)[0] = TGT_BIO;
    ((uint32_t *)buf)[1] = cmd;
    if (arg) memcpy(buf + 8, arg, arg_len);
    st = ta_cmd(fp, buf, 8 + arg_len);
    if (arg) memcpy(arg, buf + 8, arg_len);
    say("%s (11/%u): status 0x%08x (%d)\n", what, cmd, (uint32_t)st, fpc_code(st));
    return st;
}

/* 11/8: the finger ids in the loaded database. Returns the count (>= 0). */
static int bio_get_finger_ids(struct fpc_tee *fp, uint32_t *ids, int max) {
    uint8_t buf[8 + 4 + 4 * DB_MAX_TEMPLATES] = { 0 };
    uint32_t count;
    int32_t st;

    if (max > DB_MAX_TEMPLATES) max = DB_MAX_TEMPLATES;
    ((uint32_t *)buf)[0] = TGT_BIO;
    ((uint32_t *)buf)[1] = 8;
    ((uint32_t *)buf)[2] = max; /* the room the host offers */
    st = ta_cmd(fp, buf, sizeof(buf));
    if (st < 0) {
        say("finger ids (11/8): status 0x%08x (%d)\n", (uint32_t)st, fpc_code(st));
        return -EIO;
    }
    count = ((uint32_t *)buf)[2];
    if (count > (uint32_t)max) count = max;
    memcpy(ids, buf + 12, 4 * count);
    return (int)count;
}

/*
 * The chunked database transfer over target 4, as the HAL's
 * fpc_tee_{load,store}_template_db_host and send_db_{write,read}_commands do
 * it. The TA keeps one transfer open at a time: 4/14 opens it, { u32 mode at
 * byte 12 (1 host->TA, 0 TA->host), u32 size at byte 16 (not 0) }; each chunk
 * is { u32 length at byte 8, the bytes from byte 12 } and the TA answers with
 * the bytes still to go; 4/15 closes it. Pushing, the last chunk makes the TA
 * decrypt the file and replace its database; pulling, the open makes it
 * encrypt the database it holds (4/6 says how big that will be, the size
 * itself is not checked). An empty database has a header, so it moves too.
 */
static int32_t db_cmd(struct fpc_tee *fp, uint32_t cmd, uint8_t *buf, size_t len) {
    ((uint32_t *)buf)[0] = TGT_DB;
    ((uint32_t *)buf)[1] = cmd;
    return ta_cmd(fp, buf, len);
}

static int32_t db_close(struct fpc_tee *fp) {
    uint8_t buf[8];
    int32_t st = db_cmd(fp, 15, buf, sizeof(buf));

    if (st) say("db close (4/15): status 0x%08x (%d)\n", (uint32_t)st, fpc_code(st));
    return st;
}

/*
 * The transfer's own shared buffer, as the HAL's (it hands the TA one buffer
 * of up to 1 MiB: a real database moves in one chunk). Through the 4 KiB
 * command buffer a database of 325 KiB took 82 chunks of ~14 ms each: 1.1 s
 * for every load and every store (2026-12-16). Kept until close, grown when a
 * database outgrows it. *chunk is the most one chunk may carry.
 */
#define DB_XFER_MAX (1u << 20)
#define DB_SLACK 16 /* the 12-byte chunk header, and room to spare */

static uint8_t *db_buffer(struct fpc_tee *fp, uint32_t size, uint32_t *chunk) {
    size_t want = ((size_t)size + DB_SLACK + 4095) & ~(size_t)4095;

    if (want > DB_XFER_MAX) want = DB_XFER_MAX;
    if (fp->dbmem && qcomtee_memory_object_size(fp->dbmem) < want) {
        qcomtee_memory_object_release(fp->dbmem);
        fp->dbmem = NULL;
    }
    if (!fp->dbmem && qcomtee_memory_object_alloc(want, fp->root, &fp->dbmem)) {
        fp->dbmem = NULL;
        say("db transfer buffer of %zu bytes: cannot allocate\n", want);
        return NULL;
    }
    *chunk = qcomtee_memory_object_size(fp->dbmem) - DB_SLACK;
    return qcomtee_memory_object_addr(fp->dbmem);
}

/* One target-4 command in the transfer buffer: { 4, cmd, u32 at 8, ... }. */
static int32_t db_xfer(struct fpc_tee *fp, uint8_t *buf, uint32_t cmd) {
    ((uint32_t *)buf)[0] = TGT_DB;
    ((uint32_t *)buf)[1] = cmd;
    return ta_send(fp, fp->dbmem);
}

/* Push a host database file to the TA (4/14 mode 1, 4/17 chunks, 4/15). */
static int db_push_to_ta(struct fpc_tee *fp, const uint8_t *data, uint32_t size) {
    uint32_t off = 0, max, chunks = 0;
    long t0 = now_ms();
    uint8_t *buf = db_buffer(fp, size, &max);
    int32_t st;

    if (!buf) return -EIO;
    memset(buf, 0, 20);
    ((uint32_t *)buf)[3] = 1;    /* byte 12: host -> TA */
    ((uint32_t *)buf)[4] = size; /* byte 16: the file's size */
    st = db_xfer(fp, buf, 14);
    if (st) {
        say("db open to write (4/14): status 0x%08x (%d)\n", (uint32_t)st, fpc_code(st));
        db_close(fp);
        return -EIO;
    }
    while (off < size) {
        uint32_t chunk = size - off < max ? size - off : max;

        memset(buf, 0, 12);
        ((uint32_t *)buf)[2] = chunk; /* byte 8: this chunk's length */
        memcpy(buf + 12, data + off, chunk);
        st = db_xfer(fp, buf, 17);
        memset(buf + 12, 0, chunk);
        chunks++;
        if (st < 0 || (uint32_t)st != size - off - chunk) {
            int refused = !fp->ta_failed; /* the TA answered: not this file */

            say("db write (4/17) at %u of %u: status 0x%08x (%d)\n", off, size, (uint32_t)st,
                fpc_code(st));
            db_close(fp);
            return refused ? -EBADMSG : -EIO;
        }
        off += chunk;
    }
    /* The TA checks the whole file here. */
    if (db_close(fp)) return fp->ta_failed ? -EIO : -EBADMSG;
    say("database pushed: %u bytes in %u chunk(s), %ld ms\n", size, chunks, now_ms() - t0);
    return 0;
}

/* Pull the TA's database into a freshly allocated buffer (4/6 the size, 4/14
 * mode 0, 4/16 chunks, 4/15). */
static uint8_t *db_pull_from_ta(struct fpc_tee *fp, uint32_t *out_size) {
    uint8_t small[12];
    uint32_t size, off = 0, max, chunks = 0;
    long t0 = now_ms();
    uint8_t *data, *buf;
    int32_t st;

    memset(small, 0, sizeof(small));
    st = db_cmd(fp, 6, small, sizeof(small));
    size = ((uint32_t *)small)[2]; /* byte 8: the encrypted size */
    if (st || !size || size > (64u << 20)) {
        say("db size (4/6): status 0x%08x (%d), %u bytes\n", (uint32_t)st, fpc_code(st), size);
        return NULL;
    }
    buf = db_buffer(fp, size, &max);
    if (!buf) return NULL;
    memset(buf, 0, 20);
    ((uint32_t *)buf)[3] = 0;    /* byte 12: TA -> host */
    ((uint32_t *)buf)[4] = size; /* byte 16 */
    st = db_xfer(fp, buf, 14);
    if (st) {
        say("db open to read (4/14): status 0x%08x (%d)\n", (uint32_t)st, fpc_code(st));
        db_close(fp);
        return NULL;
    }
    data = malloc(size);
    if (!data) {
        db_close(fp);
        return NULL;
    }
    while (off < size) {
        uint32_t chunk = size - off < max ? size - off : max;

        memset(buf, 0, 12 + chunk);
        ((uint32_t *)buf)[2] = chunk;
        st = db_xfer(fp, buf, 16);
        chunks++;
        if (st < 0 || (uint32_t)st != size - off - chunk) {
            say("db read (4/16) at %u of %u: status 0x%08x (%d)\n", off, size, (uint32_t)st,
                fpc_code(st));
            memset(buf, 0, 12 + chunk);
            memset(data, 0, size);
            free(data);
            db_close(fp);
            return NULL;
        }
        memcpy(data + off, buf + 12, chunk);
        memset(buf + 12, 0, chunk);
        off += chunk;
    }
    if (db_close(fp)) {
        memset(data, 0, size);
        free(data);
        return NULL;
    }
    say("database pulled: %u bytes in %u chunk(s), %ld ms\n", size, chunks, now_ms() - t0);
    *out_size = size;
    return data;
}

/*
 * The files in fs_dir (through fp->dirfd): templates.db, and
 * templates.db.prev, the file a template update (11/5) replaced. A template
 * update changes no finger, so when the TA refuses an updated file the one
 * before it comes back (db_load); an enrolment or a delete removes .prev
 * first, so that no older set of fingers can return. templates.db.refused
 * is a file the TA refused, kept for a look until the next delete or clear
 * (it may hold a finger being removed).
 */
#define DB_PREV DB_NAME ".prev"
#define DB_REFUSED DB_NAME ".refused"
#define DB_TMP ".db.tmp"
/* An empty file: a delete found the stored database refused and emptied it,
 * so every finger went, also those fprintd still keeps records of. The one
 * who asked for the delete removes those records (duo-lock-helper
 * fingerprint-delete, which removes an older mark first). */
#define DB_RESET DB_NAME ".reset"

static int db_read_file(int dirfd, const char *name, uint8_t **data, uint32_t *size) {
    struct stat st;
    uint8_t *buf;
    int fd;
    ssize_t n;

    *data = NULL;
    *size = 0;
    fd = openat(dirfd, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return errno == ENOENT ? 0 : -1;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size > (64u << 20)) {
        close(fd);
        return -1;
    }
    if (st.st_size == 0) {
        close(fd);
        return 0;
    }
    buf = malloc(st.st_size);
    if (!buf) {
        close(fd);
        return -1;
    }
    n = read(fd, buf, st.st_size);
    close(fd);
    if (n != st.st_size) {
        memset(buf, 0, st.st_size);
        free(buf);
        return -1;
    }
    *data = buf;
    *size = st.st_size;
    return 0;
}

/* Written to a temp file, fsynced, renamed over templates.db, the directory
 * fsynced: a power cut leaves the old file or the new one, never a mix.
 * keep_prev (a template update): the replaced file stays as .prev. */
static int db_write_file(int dirfd, const uint8_t *data, uint32_t size, int keep_prev) {
    int fd;
    ssize_t n;

    unlinkat(dirfd, DB_TMP, 0);
    fd = openat(dirfd, DB_TMP, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return -1;
    n = write(fd, data, size);
    if (n == (ssize_t)size) n = fsync(fd);
    close(fd);
    if (n < 0) {
        unlinkat(dirfd, DB_TMP, 0);
        return -1;
    }
    if (unlinkat(dirfd, DB_PREV, 0) && errno != ENOENT) {
        unlinkat(dirfd, DB_TMP, 0);
        return -1;
    }
    if (keep_prev && linkat(dirfd, DB_NAME, dirfd, DB_PREV, 0) && errno != ENOENT)
        say("%s: not kept (%s)\n", DB_PREV, strerror(errno));
    if (renameat(dirfd, DB_TMP, dirfd, DB_NAME)) {
        unlinkat(dirfd, DB_TMP, 0);
        return -1;
    }
    fsync(dirfd); /* the rename itself survives a power cut */
    return 0;
}

/* DB_RESET: every finger went with a refused database. */
static void db_mark_reset(int dirfd) {
    int fd = openat(dirfd, DB_RESET, O_WRONLY | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);

    if (fd < 0) {
        say("%s: not made (%s)\n", DB_RESET, strerror(errno));
        return;
    }
    close(fd);
    fsync(dirfd);
}

/* Remove a file a delete must not leave behind: the refused one may hold
 * the finger that goes. */
static void db_drop_refused(int dirfd) {
    if (unlinkat(dirfd, DB_REFUSED, 0) == 0)
        fsync(dirfd);
    else if (errno != ENOENT)
        say("%s: not removed (%s)\n", DB_REFUSED, strerror(errno));
}

/* Make one file of fs_dir the TA's database: pushed, then its instance data
 * loaded (11/19). 0 done, 1 there is none (or it is empty), -EBADMSG the TA
 * refused the file, another < 0 it could not be read or moved (nothing
 * says the file is bad). */
static int db_activate(struct fpc_tee *fp, const char *name) {
    uint8_t *data = NULL;
    uint32_t size = 0;
    int rc;

    if (db_read_file(fp->dirfd, name, &data, &size)) {
        say("%s/%s: cannot read it\n", fs_dir, name);
        return -EIO;
    }
    if (size == 0) return 1;
    rc = db_push_to_ta(fp, data, size);
    memset(data, 0, size);
    free(data);
    if (rc) return rc;
    return bio_cmd(fp, 19, NULL, 0, "load instance data") < 0 ? -EIO : 0;
}

/*
 * Load the database into the TA (the HAL's set_active_group path): an empty db
 * (11/7) when the file is missing or empty, else the file's bytes; then the
 * instance data (11/19), the group id (11/10) and the finger count (11/8). The
 * TA holds one database at a time, and keeps it between operations: a load is
 * skipped while the TA holds what the file holds (db_loaded). Whatever may
 * change the TA's copy clears that first, so a change the host could not
 * store is dropped by the next operation (the HAL reloads the file too).
 */
static int db_load_empty(struct fpc_tee *fp) {
    if (bio_cmd(fp, 7, NULL, 0, "load empty db") < 0) return -EIO;
    if (bio_cmd(fp, 19, NULL, 0, "load instance data") < 0) return -EIO;
    return 0;
}

/* 0 loaded; -EBADMSG the TA refused the stored database (and .prev, if there
 * is one); another < 0 an error that says nothing about the file. */
static int db_load(struct fpc_tee *fp) {
    uint32_t gid = DB_GID, ids[DB_MAX_TEMPLATES];
    struct stat st;
    int rc;

    if (fp->db_loaded) {
        say("database: the TA holds the stored one (%d fingers)\n", fp->db_count);
        return 0;
    }
    if (fp->dirfd < 0) return -EIO;
    fp->db_count = -1;
    rc = db_activate(fp, DB_NAME);
    if (rc == -EBADMSG && fstatat(fp->dirfd, DB_PREV, &st, AT_SYMLINK_NOFOLLOW) == 0 &&
        S_ISREG(st.st_mode)) {
        /* Only when the TA refused the file itself: a failed transfer or
         * read says nothing about it, and the next operation tries again. */
        rc = db_activate(fp, DB_PREV);
        if (rc == 0) {
            /* The file a template update wrote was refused, the one before
             * it was taken: it holds the same fingers. The refused one is
             * kept aside for a look, never loaded again. */
            say("%s refused by the TA: %s (before the last template update) is back\n", DB_NAME,
                DB_PREV);
            if (renameat(fp->dirfd, DB_NAME, fp->dirfd, DB_REFUSED) == 0 &&
                renameat(fp->dirfd, DB_PREV, fp->dirfd, DB_NAME) == 0)
                fsync(fp->dirfd);
        }
    }
    if (rc < 0) return rc;
    if (rc == 1) {
        say("no database yet: loading an empty one\n");
        if (db_load_empty(fp)) return -EIO;
    }
    if (bio_cmd(fp, 10, &gid, sizeof(gid), "set group id") < 0) return -EIO;
    fp->db_count = bio_get_finger_ids(fp, ids, DB_MAX_TEMPLATES);
    if (fp->db_count < 0) return -EIO;
    fp->db_loaded = 1;
    return 0;
}

/*
 * A new, empty database in place of every stored file (templates.db, .prev,
 * .refused): clear, and a delete when the TA refuses what is stored (no
 * finger in it can match again, and the user must be able to remove them).
 * Stored at once, so the files hold no removed finger.
 */
static int db_store(struct fpc_tee *fp, int keep_prev);

static int db_reset(struct fpc_tee *fp) {
    uint32_t gid = DB_GID;

    if (fp->dirfd < 0) return -EIO;
    fp->db_loaded = 0;
    if (db_load_empty(fp)) return -EIO;
    if (bio_cmd(fp, 10, &gid, sizeof(gid), "set group id") < 0) return -EIO;
    if (db_store(fp, 0)) return -EIO;
    db_drop_refused(fp->dirfd);
    say("the database is empty now\n");
    return 0;
}

/* Store the TA's database (the HAL stores after an enrolment, a delete and a
 * template update): pulled encrypted, written atomically (db_write_file, as
 * the HAL's "<name>.bak" + rename). Then the TA holds what the file holds. */
static int db_store(struct fpc_tee *fp, int keep_prev) {
    uint32_t ids[DB_MAX_TEMPLATES], size = 0;
    uint8_t *data;
    long t0 = now_ms();
    int rc;

    fp->db_loaded = 0;
    data = db_pull_from_ta(fp, &size);
    if (!data) return -1;
    rc = db_write_file(fp->dirfd, data, size, keep_prev);
    memset(data, 0, size);
    free(data);
    if (rc) {
        say("%s/%s: cannot write the database\n", fs_dir, DB_NAME);
        return -1;
    }
    say("database stored: %u bytes, %ld ms\n", size, now_ms() - t0);
    fp->db_count = bio_get_finger_ids(fp, ids, DB_MAX_TEMPLATES);
    fp->db_loaded = fp->db_count >= 0;
    return 0;
}

/*
 * An enrol step's answer (11/2; the HAL's enroll_notify). 0: done (the TA
 * has enough of the finger). 6 and 8: the touch was taken into the template
 * (the HAL reports progress for both; 8 with Android's vendor hint 1000, "move
 * your finger slightly": the touch added little that is new). 7 partial, 9
 * imager dirty / low quality, 10 vendor 1001 "try again": the touch was not
 * used. byte 8 is the TA's count of touches still to come AT MOST: it falls by
 * one per taken touch from 23 (24 in all), and the TA ends earlier, as soon as
 * the touches cover enough of the finger (12-18 touches in the first tests).
 */
static int enrol_step_taken(int32_t st) { return st == 6 || st == 8; }

static fpc_event enrol_refusal_event(int32_t st) {
    switch (st) {
        case 7: return FPC_RETRY_PARTIAL;
        case 9: return FPC_RETRY_IMAGER_DIRTY;
        default: return FPC_RETRY_TRY_AGAIN;
    }
}

/* list: the finger ids in the database (finger-less: works on an empty db). */
int fpc_tee_list(struct fpc_tee *fp, uint32_t *ids, int max) {
    int count;

    if (max < 0) max = 0;
    if (db_load(fp)) return -1;
    count = bio_get_finger_ids(fp, ids, max);
    if (count < 0) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -1;
    }
    return count;
}

/*
 * db-check, no finger: the database both ways. Load it (the file, or an empty
 * one), pull it out of the TA and store it, push the stored file back in, and
 * count the fingers. The count (>= 0) or < 0.
 */
int fpc_tee_db_check(struct fpc_tee *fp) {
    uint32_t ids[DB_MAX_TEMPLATES];
    int n0, n1;

    if (db_load(fp)) return -1;
    n0 = bio_get_finger_ids(fp, ids, DB_MAX_TEMPLATES);
    if (n0 < 0 || db_store(fp, 0)) return -1;
    fp->db_loaded = 0; /* push the stored file back in */
    if (db_load(fp)) return -1;
    n1 = bio_get_finger_ids(fp, ids, DB_MAX_TEMPLATES);
    if (n1 != n0) {
        say("db-check: %d fingers before the round trip, %d after\n", n0, n1);
        return -1;
    }
    return n1;
}

/* delete: remove one finger id (11/9 { u32 id }), then store the database
 * back, as the HAL's remove. An id the database does not hold (FPC code -1)
 * is already gone: done, nothing to store (the HAL does the same). When the
 * TA refuses the stored database, no finger in it matches any more: it is
 * replaced by an empty one (db_reset), so that it can be removed at all, and
 * DB_RESET says that every finger went. */
int fpc_tee_delete(struct fpc_tee *fp, uint32_t id) {
    int32_t st;
    int rc = db_load(fp);

    if (rc == -EBADMSG) {
        say("the stored database is refused: finger id %u goes with it, every other too\n", id);
        if (db_reset(fp)) return -1;
        db_mark_reset(fp->dirfd);
        return 0;
    }
    if (rc) return -1;
    fp->db_loaded = 0;
    st = bio_cmd(fp, 9, &id, sizeof(id), "delete template");
    if (st < 0 && fpc_code(st) == -1) {
        say("finger id %u is not in the database: nothing to delete\n", id);
        fp->db_loaded = 1;
        db_drop_refused(fp->dirfd);
        return 0;
    }
    if (st < 0) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -1;
    }
    if (db_store(fp, 0)) return -1;
    db_drop_refused(fp->dirfd);
    return 0;
}

/* clear: every finger, whatever is stored (libfprint's clear_storage). */
int fpc_tee_clear(struct fpc_tee *fp) { return db_reset(fp) ? -1 : 0; }

/*
 * identify: capture, then 11/4 match against the loaded database. Only yes/no
 * and the finger id leave this function; the TA's auth result (3/4, a
 * keystore-signed token) is not asked for and gatekeeper is not touched.
 * Reports FPC_MATCH (finger_id) or FPC_NO_MATCH. At most TOUCHES touches
 * (the libfprint driver takes one: libfprint ends the action on a retry and
 * fprintd starts it again).
 *
 * No lift first: a finger that is already on the sensor when it is armed is
 * read at once (the power button's press-to-wake: the finger stays on). Only
 * after a capture that had a finger does the next identify wait for the
 * finger to go up first, so a resting finger is never read twice; a cancel
 * while waiting for a touch (the screen went off) ends that.
 */
/*
 * 11/5 ends the TA's identify session: FpcBioIdentifyFinish, the template
 * update when the touch matched (byte 8 = 1 when the database changed),
 * end_identify. An 11/4 that answers status 0 leaves the session open, match
 * or no match (status 4 and errors end it in the TA itself), and while it is
 * open the TA's begin enrol (11/1) is refused with FpcBio error 100 (the
 * biometry instance is not idle) = 0xf11fc064 (module 28, code -17). The
 * HAL's do_authenticate runs 11/5 after every identify with capture and
 * identify status 0; so does this. 1 = it changed the database, 0 = not,
 * < 0 = the TA refused it (the session stays marked open and the next
 * identify or enrolment runs 11/5 again first).
 */
static int identify_finish(struct fpc_tee *fp) {
    uint32_t updated = 0;
    int32_t st = bio_cmd(fp, 5, &updated, sizeof(updated), "update template / end identify");

    if (st != 0) return -EIO;
    fp->identify_open = 0;
    return updated ? 1 : 0;
}

/* An identify session left open (its 11/5 failed): end it before the next
 * biometry operation. The TA's copy of the database may have changed. */
static int identify_close_stale(struct fpc_tee *fp) {
    int r;

    if (!fp->identify_open) return 0;
    say("an identify session is still open in the TA: ending it first\n");
    fp->db_loaded = 0;
    r = identify_finish(fp);
    return r < 0 ? r : 0;
}

int fpc_tee_identify(struct fpc_tee *fp, int seconds, int touches) {
    uint8_t buf[8 + 4 + 24];
    uint32_t fid = 0;
    int32_t st;
    int r;

    if (identify_close_stale(fp) < 0) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -EIO;
    }
    if (db_load(fp)) return -EIO;
    r = capture_rounds(fp, seconds, touches, fp->need_lift); /* acquired / timeout events */
    if (r == 1 || r == -EAGAIN)
        fp->need_lift = 1; /* a finger was on it */
    else if (r == -ECANCELED)
        fp->need_lift = 0; /* stopped while waiting: the next one is a new attempt */
    if (r == 0) return -ETIMEDOUT;
    if (r < 0) return r;
    /*
     * An empty database: the TA refuses 11/4 (an error status, not "no
     * match"). fprintd identifies before every enrolment to refuse a finger
     * enrolled twice, so with nothing enrolled the touch is taken and the
     * answer is no match.
     */
    if (fp->db_count == 0) {
        say("identify: the database is empty: no match\n");
        emit(fp, FPC_NO_MATCH, 0, 0);
        return 0;
    }
    /* 11/4: arg[0] (byte 8) = the matched finger id (0 = no match). */
    memset(buf, 0, sizeof(buf));
    ((uint32_t *)buf)[0] = TGT_BIO;
    ((uint32_t *)buf)[1] = 4;
    st = ta_cmd(fp, buf, sizeof(buf));
    fid = st == 0 ? ((uint32_t *)buf)[2] : 0;
    memset(buf, 0, sizeof(buf));
    say("identify (11/4): status 0x%08x (%d)\n", (uint32_t)st, fpc_code(st));
    if (st < 0) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -EIO;
    }
    /* The answer first: the session's end below does not change it. */
    if (!fid)
        emit(fp, FPC_NO_MATCH, 0, 0);
    else
        emit(fp, FPC_MATCH, 0, fid);
    if (st != 0) return 0; /* status 4 (no match): the TA ended the session itself */
    /*
     * Status 0 leaves the TA's identify session open, match or no match:
     * 11/5 ends it (identify_finish), as the HAL does after every identify.
     * After a match the TA may fold the touch into the template; the
     * database is stored when it did. Stored atomically, the replaced file
     * kept as .prev; a failure leaves the file as it was, and the next
     * operation loads it again.
     */
    fp->identify_open = 1;
    fp->db_loaded = 0;
    r = identify_finish(fp);
    if (r == 0) {
        fp->db_loaded = 1;
    } else if (r > 0 && db_store(fp, 1)) {
        say("the template update was not stored: the file stays as it was\n");
    } else if (r < 0) {
        say("the identify session could not be ended: tried again before the next operation\n");
    }
    return 0;
}

/* What fpcrel's token check (3/3, and again at 11/3) answers, by status. */
static const char *hat_status_text(int32_t st) {
    switch ((uint32_t)st) {
        case 0: return "accepted";
        case 0xe8a34040: return "refused: token version";
        case 0xe8a3405a: return "refused: HMAC mismatch";
        case 0xe9134045:
        case 0xe9134075: return "refused: no auth-token key (3/5)";
        case 0xe913407a: return "refused: no pre-enrol challenge";
        case 0xe8a3407f: return "refused: challenge mismatch";
        case 0xe8c34089: return "refused: the challenge expired (10 min)";
    }
    return "refused";
}

/*
 * authorize: what Android's Settings and HAL do before an enrolment. fpcrel's
 * pre-enrol challenge (3/2), gatekeeper's token for it (gatekeeper.c; the
 * kernel serves TrustZone's RPMB listener for gatekeeper), the token to fpcrel
 * (3/3). fpcrel checks the token at once and again at end-enrol (11/3), which
 * must come within 10 minutes of the challenge. Needs the state directory.
 * 0 = accepted.
 */
int fpc_tee_authorize(struct fpc_tee *fp) {
    uint8_t cmd[12 + GK_HAT_LEN];
    uint32_t chal[4] = { TGT_HW_AUTH, 2, 0, 0 };
    uint64_t challenge = 0;
    int32_t st;

    if (fp->dirfd < 0) return -1;
    st = ta_cmd(fp, chal, sizeof(chal));
    memcpy(&challenge, chal + 2, sizeof(challenge));
    say("pre-enrol challenge (3/2): status 0x%08x (%d)%s\n", (uint32_t)st, fpc_code(st),
        challenge ? "" : ", no challenge");
    if (st || !challenge) return -1;
    memset(cmd, 0, sizeof(cmd));
    if (gk_hat(fp->sensor, fp->dirfd, challenge, cmd + 12)) return -1;
    ((uint32_t *)cmd)[0] = TGT_HW_AUTH;
    ((uint32_t *)cmd)[1] = 3;
    ((uint32_t *)cmd)[2] = GK_HAT_LEN;
    st = ta_cmd(fp, cmd, sizeof(cmd));
    memset(cmd, 0, sizeof(cmd));
    say("authorize enrol (3/3): status 0x%08x: %s\n", (uint32_t)st, hat_status_text(st));
    return st ? -1 : 0;
}

/* Forget OpenDuo's gatekeeper uid (delete_user) and its secret and handle. */
int fpc_tee_gatekeeper_forget(struct fpc_tee *fp) {
    if (fp->dirfd < 0) return -1;
    return gk_forget(fp->sensor, fp->dirfd);
}

/*
 * enrol: the HAL's enrolment order (authorize as above, begin 11/1, a capture
 * + step 11/2 per touch until the TA says done, end 11/3), then store the
 * database. Reports FPC_ENROL_PROGRESS (remaining) / FPC_ENROL_DONE (the new
 * finger id) and the retry events the capture loop and the step feedback
 * raise; a refused touch is followed by the next one. SECONDS is the wait for
 * each touch.
 *
 * The release TA saves only an enrolment that a gatekeeper token authorised
 * (its token-validation switch 3/6 is refused, FPC -10). When the token is
 * missing or refused, FPC_ERROR_AUTH_REQUIRED is reported before any capture.
 */
int fpc_tee_enrol(struct fpc_tee *fp, uint32_t *new_id, int seconds) {
    uint32_t before[DB_MAX_TEMPLATES], after[DB_MAX_TEMPLATES], gid = DB_GID, fid = 0;
    long deadline;
    int32_t st;
    int taken = 0, n0, n1, i, j, r;

    if (new_id) *new_id = 0;
    if (identify_close_stale(fp)) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -EIO;
    }
    if (db_load(fp)) return -EIO;
    n0 = bio_get_finger_ids(fp, before, DB_MAX_TEMPLATES);
    if (n0 < 0) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -EIO;
    }
    if (n0 >= DB_MAX_TEMPLATES) {
        emit(fp, FPC_ERROR_NO_SPACE, 0, 0);
        return -ENOSPC;
    }
    if (fpc_tee_authorize(fp)) {
        emit(fp, FPC_ERROR_AUTH_REQUIRED, 0, 0);
        return 1;
    }
    fp->db_loaded = 0; /* the TA's copy changes from here until it is stored */
    if (bio_cmd(fp, 1, NULL, 0, "begin enrol") < 0) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -EIO;
    }
    deadline = now_ms() + seconds * 1000L;
    for (;;) {
        uint8_t remaining[4] = { 0 };
        uint32_t rem;
        long left = deadline - now_ms();

        if (left > 0) {
            /* the acquired / timeout events; always the finger up first */
            r = capture_rounds(fp, (int)((left + 999) / 1000), 1, 1);
        } else {
            emit(fp, FPC_TIMEOUT, 0, 0);
            r = 0;
        }
        if (r == -EAGAIN) { /* a refused touch: its retry event is out */
            deadline = now_ms() + seconds * 1000L;
            continue;
        }
        if (r <= 0) {
            bio_cmd(fp, 3, NULL, 0, "end enrol (abort)");
            return r == 0 ? -ETIMEDOUT : r;
        }
        st = bio_cmd(fp, 2, remaining, sizeof(remaining), "enrol step");
        if (st < 0) {
            emit(fp, FPC_ERROR_HW, 0, 0);
            bio_cmd(fp, 3, NULL, 0, "end enrol (abort)");
            return -EIO;
        }
        deadline = now_ms() + seconds * 1000L;
        if (st == 0) { /* the TA has enough of the finger */
            say("touch %d taken: the TA has enough\n", taken + 1);
            break;
        }
        memcpy(&rem, remaining, sizeof(rem));
        if (enrol_step_taken(st)) {
            taken++;
            say("touch %d taken%s; at most %u more\n", taken,
                st == 8 ? " (it added little: move the finger slightly)" : "", rem);
            emit(fp, FPC_ENROL_PROGRESS, (int)rem, 0);
        } else {
            say("touch not used (status %d)\n", st);
            emit(fp, enrol_refusal_event(st), (int)rem, 0);
        }
    }
    /* 11/3 runs end-enrol + the allowance check + add-to-database in the TA. */
    st = bio_cmd(fp, 3, &gid, sizeof(gid), "end enrol");
    if (st) {
        say("enrol NOT saved: the TA refused the finished enrolment (status 0x%08x: %s).\n",
            (uint32_t)st, hat_status_text(st));
        emit(fp, FPC_ERROR_AUTH_REQUIRED, 0, 0);
        return 1;
    }
    /* The new finger id: the one the database did not have before. */
    n1 = bio_get_finger_ids(fp, after, DB_MAX_TEMPLATES);
    for (i = 0; i < n1 && !fid; i++) {
        for (j = 0; j < n0 && before[j] != after[i]; j++);
        if (j == n0) fid = after[i];
    }
    if (db_store(fp, 0)) {
        emit(fp, FPC_ERROR_HW, 0, 0);
        return -EIO;
    }
    say("enrolled: finger id %u\n", fid);
    if (new_id) *new_id = fid;
    emit(fp, FPC_ENROL_DONE, 0, fid);
    return 0;
}

/* ---- QTEE's file service (listener 0xa), in FS_DIR ------------------------ */

#define FS_LISTENER_ID 0xa
#define FS_BUF_LEN (20 * 1024)
#define FS_NAME_LEN 256
#define FS_DATA_LEN 20000

enum {
    FS_OPEN = 0x202,
    FS_OPENAT,
    FS_CREAT = 0x206,
    FS_READ,
    FS_WRITE,
    FS_CLOSE,
    FS_LSEEK,
    FS_UNLINK = 0x20c,
    FS_MKDIR = 0x210,
    FS_TESTDIR,
    FS_REMOVE = 0x213,
    FS_SYNC = 0x216,
    FS_RENAME,
    FS_GET_ERRNO = 0x21c,
};

/*
 * Android's secure file system lives under these roots (qseecomd serves them
 * from the persist partition and /data). Serving them here would start a
 * second, divergent copy of TrustZone's state, so they are refused: OpenDuo
 * serves the TA's own scratch files only.
 */
static int fs_android_path(const char *path) {
    static const char *const roots[] = { "/persist", "/data", "/mnt", "/vendor", "/efs" };
    size_t i, n;

    while (*path == '/' && path[1] == '/') path++;
    for (i = 0; i < sizeof(roots) / sizeof(roots[0]); i++) {
        n = strlen(roots[i]);
        if (!strncmp(path, roots[i], n) && (path[n] == '/' || !path[n])) return 1;
    }
    return 0;
}

/* QTEE's path -> one file name in FS_DIR ("/a/b.dat" -> "a_b.dat"). */
static int fs_name(const char *path, char *name) {
    size_t i, n = 0;

    if (strnlen(path, FS_NAME_LEN) == FS_NAME_LEN || fs_android_path(path)) {
        say("fs: %s refused (Android's secure file system is not served)\n",
            strnlen(path, FS_NAME_LEN) == FS_NAME_LEN ? "a long path" : "a path");
        errno = EACCES;
        return -1;
    }

    for (i = 0; i < FS_NAME_LEN && path[i]; i++) {
        if (path[i] == '/' && n == 0) continue;
        name[n++] = path[i] == '/' ? '_' : path[i];
    }
    name[n] = 0;
    if (i == FS_NAME_LEN || !n || !strcmp(name, ".") || !strcmp(name, "..")) {
        errno = EINVAL;
        return -1;
    }
    return 0;
}

static int fs_fd_ok(struct fs_listener *fs, int fd) {
    int i;

    for (i = 0; i < FS_MAX_FDS; i++)
        if (fs->fds[i] == fd && fd >= 0) return i;
    errno = EBADF;
    return -1;
}

static int fs_open(struct fs_listener *fs, const char *path, int flags) {
    char name[FS_NAME_LEN + 1];
    int fd, i;

    flags &= O_ACCMODE | O_CREAT | O_TRUNC | O_APPEND | O_EXCL;
    if (fs_name(path, name)) return -1;
    for (i = 0; i < FS_MAX_FDS && fs->fds[i] >= 0; i++);
    if (i == FS_MAX_FDS) {
        errno = EMFILE;
        return -1;
    }
    fd = openat(fs->dirfd, name, flags | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd >= 0) fs->fds[i] = fd;
    say("fs: open %s flags 0x%x -> %d\n", name, flags, fd);
    return fd;
}

static int32_t fs_request(struct fs_listener *fs, uint8_t *b) {
    uint32_t cmd = *(uint32_t *)b;
    char name[FS_NAME_LEN + 1] = "", name2[FS_NAME_LEN + 1] = "";
    int32_t ret = -1;
    int fd, i;

    errno = 0;
    switch (cmd) {
        case FS_OPEN: /* { cmd, path[256], flags } -> { cmd, ret } */
            ret = fs_open(fs, (char *)b + 4, *(int32_t *)(b + 4 + FS_NAME_LEN));
            break;
        case FS_OPENAT: /* { cmd, dirfd, path[256], flags }: dirfd is ignored */
            ret = fs_open(fs, (char *)b + 8, *(int32_t *)(b + 8 + FS_NAME_LEN));
            break;
        case FS_CREAT: /* { cmd, path[256], mode } */
            ret = fs_open(fs, (char *)b + 4, O_CREAT | O_WRONLY | O_TRUNC);
            break;
        case FS_READ: { /* { cmd, fd, count } -> { cmd, data[20000], ret } */
            uint32_t count = *(uint32_t *)(b + 8);

            fd = *(int32_t *)(b + 4);
            if (fs_fd_ok(fs, fd) >= 0 && count <= FS_DATA_LEN) ret = read(fd, b + 4, count);
            *(int32_t *)(b + 4 + FS_DATA_LEN) = ret;
            say("fs: read %d: %u -> %d\n", fd, count, ret);
            fs->last_errno = errno;
            return 0;
        }
        case FS_WRITE: { /* { cmd, fd, data[20000], count } -> { cmd, ret } */
            uint32_t count = *(uint32_t *)(b + 8 + FS_DATA_LEN);

            fd = *(int32_t *)(b + 4);
            if (fs_fd_ok(fs, fd) >= 0 && count <= FS_DATA_LEN) ret = write(fd, b + 8, count);
            say("fs: write %d: %u -> %d\n", fd, count, ret);
            break;
        }
        case FS_CLOSE: /* { cmd, fd } */
            fd = *(int32_t *)(b + 4);
            i = fs_fd_ok(fs, fd);
            if (i >= 0) {
                ret = close(fd);
                fs->fds[i] = -1;
            }
            say("fs: close %d -> %d\n", fd, ret);
            break;
        case FS_LSEEK: /* { cmd, fd, s32 offset, whence } */
            fd = *(int32_t *)(b + 4);
            if (fs_fd_ok(fs, fd) >= 0) ret = lseek(fd, *(int32_t *)(b + 8), *(int32_t *)(b + 12));
            break;
        case FS_SYNC: /* { cmd, fd } */
            fd = *(int32_t *)(b + 4);
            if (fs_fd_ok(fs, fd) >= 0) ret = fsync(fd);
            break;
        case FS_UNLINK: /* { cmd, path[256] } */
        case FS_REMOVE:
            if (!fs_name((char *)b + 4, name)) ret = unlinkat(fs->dirfd, name, 0);
            say("fs: remove %s -> %d\n", name, ret);
            break;
        case FS_MKDIR: /* directories are flattened: they always exist */
        case FS_TESTDIR: ret = 0; break;
        case FS_RENAME: /* { cmd, old[256], new[256] } */
            if (!fs_name((char *)b + 4, name) && !fs_name((char *)b + 4 + FS_NAME_LEN, name2))
                ret = renameat(fs->dirfd, name, fs->dirfd, name2);
            say("fs: rename -> %d\n", ret);
            break;
        case FS_GET_ERRNO:
            ret = fs->last_errno;
            *(int32_t *)(b + 4) = ret;
            return 0;
        default:
            say("fs: request 0x%x not served\n", cmd);
            errno = ENOSYS;
            break;
    }
    fs->last_errno = ret < 0 ? errno : 0;
    *(int32_t *)(b + 4) = ret;
    return 0;
}

/* IListenerCBO: op 0 request (the message is in our buffer), op 1 wait. */
static qcomtee_result_t fs_dispatch(struct qcomtee_object *object, qcomtee_op_t op,
                                    struct qcomtee_param *params, int num) {
    static uint32_t is64;
    int i;

    struct fs_listener *fs = (struct fs_listener *)object; /* its first member */

    if (op == 1) return QCOMTEE_OK;
    if (op != 0) return QCOMTEE_ERROR_INVALID;
    fs_request(fs, fs->buf);
    for (i = 0; i < num; i++) {
        if (params[i].attr == QCOMTEE_OBJREF_OUTPUT)
            params[i].object = QCOMTEE_OBJECT_NULL;
        else if (params[i].attr == QCOMTEE_UBUF_OUTPUT && i == 1 && params[i].ubuf.size >= 4) {
            memcpy(params[i].ubuf.addr, &is64, sizeof(is64));
            params[i].ubuf.size = sizeof(is64);
        } else if (params[i].attr == QCOMTEE_UBUF_OUTPUT)
            params[i].ubuf.size = 0;
    }
    return QCOMTEE_OK;
}

static void fs_release(struct qcomtee_object *object) { (void)object; }

static struct qcomtee_object_ops fs_ops = {
    .release = fs_release,
    .dispatch = fs_dispatch,
};

/* A directory at DIRFD/NAME (NAME absolute when DIRFD is AT_FDCWD): made
 * when missing; root's, 0700, never a symlink. Its fd, or -1. */
static int private_dir_open(int dirfd, const char *name, const char *what) {
    struct stat st;
    int fd;

    if (mkdirat(dirfd, name, 0700) && errno != EEXIST) return -1;
    fd = openat(dirfd, name, O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0 || fstat(fd, &st) || st.st_uid != 0 || (st.st_mode & 077)) {
        say("%s: must be root's directory, mode 0700\n", what);
        if (fd >= 0) close(fd);
        return -1;
    }
    return fd;
}

/*
 * The file service, registered once per process (qtee.fs) and served until
 * it ends: QTEE keeps the listener, and the callback object with it, as long
 * as the process's tee context lives. On the heap, never freed. Its files
 * are in FS_SUBDIR, apart from the database and gatekeeper's files. The
 * caller holds qtee.lock.
 */
static int fs_register(struct fpc_tee *fp) {
    struct fs_listener *fs;
    struct qcomtee_object *reg;
    struct qcomtee_param p[3];
    qcomtee_result_t result = 0;
    uint32_t uid = 87, id = FS_LISTENER_ID; /* CRegisterListenerCBO */
    int i;

    if (qtee.fs) return 0;
    fs = calloc(1, sizeof(*fs));
    if (!fs) return -1;
    for (i = 0; i < FS_MAX_FDS; i++) fs->fds[i] = -1;
    fs->dirfd = private_dir_open(fp->dirfd, FS_SUBDIR, FS_SUBDIR);
    if (fs->dirfd < 0) {
        free(fs);
        return -1;
    }
    if (qcomtee_memory_object_alloc(FS_BUF_LEN, qtee.root, &fs->mem)) {
        close(fs->dirfd);
        free(fs);
        return -1;
    }
    fs->buf = qcomtee_memory_object_addr(fs->mem);
    /* From here QTEE may hold the object: a failure leaves it as it is. */
    if (qcomtee_object_cb_init(&fs->object, &fs_ops, qtee.root)) return -1;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = &uid;
    p[0].ubuf.size = sizeof(uid);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    if (qcomtee_object_invoke(qtee.env, 0, p, 2, &result) || result) {
        say("listener registry: result %d\n", result);
        return -1;
    }
    reg = p[1].object;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = &id;
    p[0].ubuf.size = sizeof(id);
    p[1].attr = QCOMTEE_OBJREF_INPUT;
    p[1].object = &fs->object;
    p[2].attr = QCOMTEE_OBJREF_INPUT;
    p[2].object = fs->mem;
    result = 0;
    /* 0 is IRegisterListenerCBO_register. */
    i = qcomtee_object_invoke(reg, 0, p, 3, &result);
    qcomtee_object_refs_dec(reg);
    say("file service listener 0x%x in %s/%s: ioctl %d, result %d\n", id, fs_dir, FS_SUBDIR, i,
        result);
    if (i || result) return -1;
    qtee.fs = fs;
    return 0;
}

/* ---- The public API (fpc_tee.h) ------------------------------------------ */

void fpc_tee_set_callback(struct fpc_tee *fp, fpc_event_cb cb, void *user) {
    fp->cb = cb;
    fp->cb_user = user;
}

/*
 * Open the reader: power the sensor, load the TA, serve the file service (if
 * asked), and run the stock HAL's open sequence (build info, sensor init and
 * sleep, bio init, the auth-token key, the OTP info). fs_dir is where the
 * file service and the template database live.
 */
int fpc_tee_open(struct fpc_tee **out, const char *ta_dir, const char *dir, int with_fs) {
    struct fpc_tee *fp = calloc(1, sizeof(*fp));
    int i;

    *out = NULL;
    if (!fp) return -1;
    fp->sensor = -1;
    fp->dirfd = -1;
    fp->cancel_fd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    if (fp->cancel_fd < 0) {
        say("eventfd: %s\n", strerror(errno));
        goto fail;
    }
    if (dir) fs_dir = dir;
    fp->sensor = open(DEV_SENSOR, O_RDWR | O_CLOEXEC);
    if (fp->sensor < 0) {
        say("%s: %s\n", DEV_SENSOR, strerror(errno));
        goto fail;
    }
    say("sensor powered, interrupt line %d\n", irq_level(fp));
    if (tee_open(fp)) goto fail;
    if (dir || with_fs) {
        fp->dirfd = private_dir_open(AT_FDCWD, fs_dir, fs_dir);
        if (fp->dirfd < 0) goto fail;
    }
    if (with_fs) {
        pthread_mutex_lock(&qtee.lock);
        i = fs_register(fp);
        pthread_mutex_unlock(&qtee.lock);
        if (i) goto fail;
    }
    if (ta_load(fp, ta_dir)) goto fail;
    if (build_info(fp)) goto fail;
    if (sensor_cmd(fp, 0, NULL, 0)) goto fail; /* the sensor's init */
    if (sensor_cmd(fp, 5, NULL, 0)) goto fail; /* to sleep, as the HAL does */
    if (simple_cmd(fp, TGT_BIO, 0, "bio init") < 0) goto fail;
    if (hw_auth_init(fp)) goto fail;
    otp_info(fp);
    *out = fp;
    return 0;
fail:
    fpc_tee_close(fp);
    return -1;
}

/* Unload the TA and power the sensor down; the session (qtee) stays. */
void fpc_tee_close(struct fpc_tee *fp) {
    if (!fp) return;
    if (fp->app) {
        sensor_cmd(fp, 5, NULL, 0); /* to sleep */
        qcomtee_object_refs_dec(fp->app);
    }
    if (fp->shared) qcomtee_memory_object_release(fp->shared);
    if (fp->dbmem) qcomtee_memory_object_release(fp->dbmem);
    if (fp->dirfd >= 0) close(fp->dirfd);
    if (fp->sensor >= 0) close(fp->sensor);
    if (fp->cancel_fd >= 0) close(fp->cancel_fd);
    say("released (the TA unloads with its last reference)\n");
    free(fp);
}

/* The diagnostic finger ops (the CLI's wait-finger / wait-finger-up / capture). */
int fpc_tee_wait_finger(struct fpc_tee *fp, int seconds) {
    return wait_finger(fp, now_ms() + seconds * 1000L);
}

int fpc_tee_wait_finger_up(struct fpc_tee *fp, int seconds) {
    int told = 0;

    return wait_finger_up(fp, now_ms() + seconds * 1000L, &told);
}

int fpc_tee_capture(struct fpc_tee *fp, int seconds, int touches) {
    return capture_rounds(fp, seconds, touches, 1);
}
