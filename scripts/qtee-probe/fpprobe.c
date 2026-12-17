// SPDX-License-Identifier: BSD-3-Clause
/*
 * fpprobe: does the Surface Duo 2's QTEE answer over mainline's qcomtee
 * (/dev/tee0), and can it load (and unload) the fingerprint TA?
 *
 * Built on libqcomtee of github.com/quic/quic-teec (BSD-3-Clause); the root
 * and supplicant set-up follows its tests/common.c. Operation numbers: the
 * Mink IDLs of github.com/qualcomm/minkipc and the downstream kernels'
 * IQSEEComCompatAppLoader.h / IQSEEComCompat.h.
 *
 *   fpprobe info                 version ioctl, client env, read-only services
 *   fpprobe info5                the same with the client env of root op 5
 *   fpprobe lookup NAME          IQSEEComCompatAppLoader (UID 122): lookupTA
 *   fpprobe buildinfo FILE NAME  load, one get_build_info request, release
 *   fpprobe authkey FILE NAME    load, get_build_info, the auth-token key from
 *                                keymaster64 (kmkey debug module) to the TA
 *                                as target 3 / command 5, release
 *   fpprobe load3 FILE           IAppLoader (UID 3): loadFromBuffer, unload
 *   fpprobe load122 FILE NAME    IQSEEComCompatAppLoader (UID 122):
 *                                lookupTA, loadFromBuffer, unload
 *
 * As root (/dev/tee0 is root's). FILE is the TA as one ELF (squash-mdt joins
 * the stock fpcrel.mdt + .b00-.b07 of the modem partition), NAME "fpcrel".
 * Results on the phone: docs/STOCK-KERNEL-GAPS.md "Fingerprint: the QTEE
 * probe". On QTEE 5.2 IQSEEComCompat.unload answers "invalid": the TA is
 * unloaded when its last object reference is released.
 *
 * No listener (file system, RPMB, time) is offered to QTEE: the only
 * callback object is the credentials object of the client env.
 */
#include <errno.h>
#include <fcntl.h>
#include <linux/tee.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <qcomtee_object.h>
#include <qcomtee_object_types.h>

#define DEV_TEE "/dev/tee0"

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

static struct qcomtee_object *get_root(void) {
    struct supplicant *sup = calloc(1, sizeof(*sup));
    struct qcomtee_object *root;

    if (!sup) return QCOMTEE_OBJECT_NULL;
    root = qcomtee_object_root_init(DEV_TEE, tee_call, supplicant_release, sup);
    if (root == QCOMTEE_OBJECT_NULL) {
        printf("root object: init failed (%s)\n", strerror(errno));
        free(sup);
        return QCOMTEE_OBJECT_NULL;
    }
    sup->root = root;
    if (pthread_create(&sup->thread, NULL, supplicant_worker, sup)) {
        sup->thread = 0;
        qcomtee_object_refs_dec(root);
        return QCOMTEE_OBJECT_NULL;
    }
    return root;
}

static uint32_t env_op = 2;

static struct qcomtee_object *get_client_env(struct qcomtee_object *root) {
    struct qcomtee_object *creds;
    struct qcomtee_param p[2];
    qcomtee_result_t result = 0;
    int ret;

    if (qcomtee_object_credentials_init(root, &creds)) {
        printf("client env: no credentials object\n");
        return QCOMTEE_OBJECT_NULL;
    }
    p[0].attr = QCOMTEE_OBJREF_INPUT;
    p[0].object = creds;
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    /*
	 * 2 is IClientEnv_OP_registerAsClient (on the root object); 5 is the
	 * kernel's QCOMTEE_ROOT_OP_REG_WITH_CREDENTIALS ("info5").
	 */
    ret = qcomtee_object_invoke(root, env_op, p, 2, &result);
    printf("client env: root op %u: ioctl %d, result %d\n", env_op, ret, result);
    if (ret) {
        qcomtee_object_refs_dec(creds);
        return QCOMTEE_OBJECT_NULL;
    }
    return result ? QCOMTEE_OBJECT_NULL : p[1].object;
}

static struct qcomtee_object *open_service(struct qcomtee_object *env, uint32_t uid) {
    struct qcomtee_param p[2];
    qcomtee_result_t result = 0;
    int ret;

    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = &uid;
    p[0].ubuf.size = sizeof(uid);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    /* 0 is IClientEnv_OP_open. */
    ret = qcomtee_object_invoke(env, 0, p, 2, &result);
    printf("service UID %u: ioctl %d, result %d%s\n", uid, ret, result,
           !ret && !result ? " (object obtained)" : "");
    return ret || result ? QCOMTEE_OBJECT_NULL : p[1].object;
}

static void info(struct qcomtee_object *env) {
    struct qcomtee_object *o;
    struct qcomtee_param p[2];
    qcomtee_result_t result;
    uint32_t id, ver;
    struct { uint32_t total, used, free, overhead, wasted, largest; } heap;
    int ret;

    /* IFeatureVersions (2033): get(10) = the QTEE version, read-only. */
    o = open_service(env, 2033);
    if (o) {
        id = 10;
        ver = 0;
        result = 0;
        p[0].attr = QCOMTEE_UBUF_INPUT;
        p[0].ubuf.addr = &id;
        p[0].ubuf.size = sizeof(id);
        p[1].attr = QCOMTEE_UBUF_OUTPUT;
        p[1].ubuf.addr = &ver;
        p[1].ubuf.size = sizeof(ver);
        ret = qcomtee_object_invoke(o, 0, p, 2, &result);
        printf("  FeatureVersions.get(10): ioctl %d, result %d, QTEE version %u.%u.%u (0x%08x)\n",
               ret, result, (ver >> 22) & 0xff, (ver >> 12) & 0xff, ver & 0xfff, ver);
        qcomtee_object_refs_dec(o);
    }
    /* IDiagnostics (143): queryHeapInfo, read-only. */
    o = open_service(env, 143);
    if (o) {
        memset(&heap, 0, sizeof(heap));
        result = 0;
        p[0].attr = QCOMTEE_UBUF_OUTPUT;
        p[0].ubuf.addr = &heap;
        p[0].ubuf.size = sizeof(heap);
        ret = qcomtee_object_invoke(o, 0, p, 1, &result);
        printf("  Diagnostics.queryHeapInfo: ioctl %d, result %d, heap total %u used %u free %u "
               "largest free %u\n",
               ret, result, heap.total, heap.used, heap.free, heap.largest);
        qcomtee_object_refs_dec(o);
    }
    /* The two app loaders: opened only. */
    o = open_service(env, 3);
    if (o) qcomtee_object_refs_dec(o);
    o = open_service(env, 122);
    if (o) qcomtee_object_refs_dec(o);
}

static void *read_file(const char *path, size_t *size) {
    struct stat st;
    void *buf;
    FILE *f = fopen(path, "rb");

    if (!f || fstat(fileno(f), &st)) {
        printf("%s: %s\n", path, strerror(errno));
        return NULL;
    }
    buf = malloc(st.st_size);
    if (!buf || fread(buf, 1, st.st_size, f) != (size_t)st.st_size) {
        printf("%s: short read\n", path);
        fclose(f);
        free(buf);
        return NULL;
    }
    fclose(f);
    *size = st.st_size;
    return buf;
}

static void load3(struct qcomtee_object *env, const char *path) {
    struct qcomtee_object *loader, *ctl;
    struct qcomtee_param p[2];
    qcomtee_result_t result = 0;
    size_t size;
    void *elf;
    int ret;

    loader = open_service(env, 3);
    if (!loader) return;
    elf = read_file(path, &size);
    if (!elf) goto out;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = elf;
    p[0].ubuf.size = size;
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    /* 0 is IAppLoader_OP_loadFromBuffer. */
    ret = qcomtee_object_invoke(loader, 0, p, 2, &result);
    free(elf);
    printf("IAppLoader.loadFromBuffer(%zu bytes): ioctl %d, result %d\n", size, ret, result);
    if (ret || result) goto out;
    ctl = p[1].object;
    printf("LOADED (IAppController obtained)\n");
    /* 1 is IAppController_OP_unload. */
    result = 0;
    ret = qcomtee_object_invoke(ctl, 1, NULL, 0, &result);
    printf("IAppController.unload: ioctl %d, result %d\n", ret, result);
    qcomtee_object_refs_dec(ctl);
out:
    qcomtee_object_refs_dec(loader);
}

static void load122(struct qcomtee_object *env, const char *path, const char *name) {
    struct qcomtee_object *loader, *app;
    struct qcomtee_param p[4];
    qcomtee_result_t result = 0;
    char dist[256];
    size_t size;
    void *elf;
    int ret;

    loader = open_service(env, 122);
    if (!loader) return;
    /* 2 is IQSEEComCompatAppLoader_OP_lookupTA: is it loaded already? */
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = (void *)name;
    p[0].ubuf.size = strlen(name);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    ret = qcomtee_object_invoke(loader, 2, p, 2, &result);
    printf("IQSEEComCompatAppLoader.lookupTA(%s): ioctl %d, result %d\n", name, ret, result);
    if (!ret && !result) {
        printf("already loaded by someone else: not touching it\n");
        qcomtee_object_refs_dec(p[1].object);
        goto out;
    }
    elf = read_file(path, &size);
    if (!elf) goto out;
    memset(dist, 0, sizeof(dist));
    result = 0;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = elf;
    p[0].ubuf.size = size;
    p[1].attr = QCOMTEE_UBUF_INPUT;
    p[1].ubuf.addr = (void *)name;
    p[1].ubuf.size = strlen(name);
    p[2].attr = QCOMTEE_UBUF_OUTPUT;
    p[2].ubuf.addr = dist;
    p[2].ubuf.size = sizeof(dist) - 1;
    p[3].attr = QCOMTEE_OBJREF_OUTPUT;
    /* 1 is IQSEEComCompatAppLoader_OP_loadFromBuffer. */
    ret = qcomtee_object_invoke(loader, 1, p, 4, &result);
    free(elf);
    printf("IQSEEComCompatAppLoader.loadFromBuffer(%zu bytes, \"%s\"): ioctl %d, result %d\n", size,
           name, ret, result);
    if (ret || result) goto out;
    app = p[3].object;
    printf("LOADED: distinguished name \"%s\" (%zu bytes)\n", dist, (size_t)p[2].ubuf.size);
    /* 2 is IQSEEComCompat_OP_unload. */
    result = 0;
    ret = qcomtee_object_invoke(app, 2, NULL, 0, &result);
    printf("IQSEEComCompat.unload: ioctl %d, result %d\n", ret, result);
    qcomtee_object_refs_dec(app);
    /* Gone? */
    result = 0;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = (void *)name;
    p[0].ubuf.size = strlen(name);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    ret = qcomtee_object_invoke(loader, 2, p, 2, &result);
    printf("IQSEEComCompatAppLoader.lookupTA(%s) after unload: ioctl %d, result %d\n", name, ret,
           result);
    if (!ret && !result) qcomtee_object_refs_dec(p[1].object);
out:
    qcomtee_object_refs_dec(loader);
}

/*
 * Load FILE as NAME through IQSEEComCompatAppLoader, unless something else
 * has it loaded already. Returns the IQSEEComCompat object (releasing the
 * last reference unloads the TA) and the loader in *loader.
 */
static struct qcomtee_object *load_ta(struct qcomtee_object *env, const char *path,
                                      const char *name, struct qcomtee_object **loader) {
    struct qcomtee_param p[4];
    qcomtee_result_t result = 0;
    char dist[256];
    size_t size;
    void *elf;
    int ret;

    *loader = open_service(env, 122);
    if (!*loader) return QCOMTEE_OBJECT_NULL;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = (void *)name;
    p[0].ubuf.size = strlen(name);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    ret = qcomtee_object_invoke(*loader, 2, p, 2, &result);
    if (!ret && !result) {
        printf("%s is loaded by someone else: not touching it\n", name);
        qcomtee_object_refs_dec(p[1].object);
        return QCOMTEE_OBJECT_NULL;
    }
    elf = read_file(path, &size);
    if (!elf) return QCOMTEE_OBJECT_NULL;
    memset(dist, 0, sizeof(dist));
    result = 0;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = elf;
    p[0].ubuf.size = size;
    p[1].attr = QCOMTEE_UBUF_INPUT;
    p[1].ubuf.addr = (void *)name;
    p[1].ubuf.size = strlen(name);
    p[2].attr = QCOMTEE_UBUF_OUTPUT;
    p[2].ubuf.addr = dist;
    p[2].ubuf.size = sizeof(dist) - 1;
    p[3].attr = QCOMTEE_OBJREF_OUTPUT;
    ret = qcomtee_object_invoke(*loader, 1, p, 4, &result);
    free(elf);
    printf("loadFromBuffer(\"%s\"): ioctl %d, result %d, distinguished name \"%s\"\n", name, ret,
           result, dist);
    return ret || result ? QCOMTEE_OBJECT_NULL : p[3].object;
}

/*
 * One command to the TA the way the stock HAL's fpc_tac_transfer() sends it:
 * a 64-byte QSEECom request { u32 size of the shared buffer, u32 its address
 * (patched in at offset 4) }, the response's first word the TA's status; the
 * command { u32 target, u32 command, ... } lives in the shared buffer (a
 * memory object), which comes back in cmd. Returns the ioctl / object result,
 * the TA's status in *status.
 */
static int ta_send(struct qcomtee_object *root, struct qcomtee_object *app, void *cmd, size_t len,
                   int32_t *status) {
    struct qcomtee_object *mem;
    struct qcomtee_param p[10];
    qcomtee_result_t result = 0;
    uint8_t req[64], rsp[64];
    uint32_t emb = 4, is64 = 1;
    uint8_t *shared;
    size_t i;
    int ret;

    if (qcomtee_memory_object_alloc(len, root, &mem)) {
        printf("memory object: allocation failed\n");
        return -1;
    }
    shared = qcomtee_memory_object_addr(mem);
    memset(shared, 0, qcomtee_memory_object_size(mem));
    memcpy(shared, cmd, len);
    memset(req, 0, sizeof(req));
    memset(rsp, 0, sizeof(rsp));
    *(uint32_t *)(req + 0) = len;

    /* IQSEEComCompat.sendRequest (op 0): 4 BI, 2 BO, 4 OI. */
    p[0].attr = QCOMTEE_UBUF_INPUT;  /* reqIn */
    p[0].ubuf.addr = req;
    p[0].ubuf.size = sizeof(req);
    p[1].attr = QCOMTEE_UBUF_INPUT;  /* rspIn */
    p[1].ubuf.addr = rsp;
    p[1].ubuf.size = sizeof(rsp);
    p[2].attr = QCOMTEE_UBUF_INPUT;  /* embedded buffer offsets */
    p[2].ubuf.addr = &emb;
    p[2].ubuf.size = sizeof(emb);
    p[3].attr = QCOMTEE_UBUF_INPUT;  /* is64 */
    p[3].ubuf.addr = &is64;
    p[3].ubuf.size = sizeof(is64);
    p[4].attr = QCOMTEE_UBUF_OUTPUT; /* reqOut */
    p[4].ubuf.addr = req;
    p[4].ubuf.size = sizeof(req);
    p[5].attr = QCOMTEE_UBUF_OUTPUT; /* rspOut */
    p[5].ubuf.addr = rsp;
    p[5].ubuf.size = sizeof(rsp);
    p[6].attr = QCOMTEE_OBJREF_INPUT;
    p[6].object = mem;
    for (i = 7; i < 10; i++) {
        p[i].attr = QCOMTEE_OBJREF_INPUT;
        p[i].object = QCOMTEE_OBJECT_NULL;
    }
    ret = qcomtee_object_invoke(app, 0, p, 10, &result);
    *status = *(int32_t *)rsp;
    if (!ret && !result) memcpy(cmd, shared, len);
    qcomtee_memory_object_release(mem);
    return ret ? ret : (int)result;
}

/*
 * Load FILE as NAME, send the fingerprint HAL's fpc_tee_get_build_info
 * request once (target 12, command 1: the TA's build string, read-only),
 * release everything (which unloads the TA). The command:
 * { u32 target, u32 command, u32 status?, ..., u32 capacity at 20,
 * char build_info[0x400] at 24 } (0x418 bytes).
 */
static int get_build_info(struct qcomtee_object *root, struct qcomtee_object *app) {
    uint8_t cmd[0x418];
    char text[201];
    int32_t status = 0;
    size_t i;
    int ret;

    memset(cmd, 0, sizeof(cmd));
    *(uint32_t *)(cmd + 0) = 12;     /* target */
    *(uint32_t *)(cmd + 4) = 1;      /* command: get build info */
    *(uint32_t *)(cmd + 20) = 0x400; /* capacity of the string */
    ret = ta_send(root, app, cmd, sizeof(cmd), &status);
    printf("sendRequest(get_build_info): result %d, TA status %d (0x%08x), shared[8] %d\n", ret,
           status, (uint32_t)status, *(int32_t *)(cmd + 8));
    if (ret) return ret;
    for (i = 0; i < 200 && cmd[24 + i]; i++)
        text[i] = cmd[24 + i] >= 0x20 && cmd[24 + i] < 0x7f ? cmd[24 + i] : '.';
    text[i] = 0;
    printf("build info: \"%s\"\n", text);
    return status;
}

static void buildinfo(struct qcomtee_object *root, struct qcomtee_object *env, const char *path,
                      const char *name) {
    struct qcomtee_object *loader, *app;

    app = load_ta(env, path, name, &loader);
    if (app) {
        get_build_info(root, app);
        qcomtee_object_refs_dec(app);
    }
    if (loader) qcomtee_object_refs_dec(loader);
}

#define KMKEY_PATH "/sys/kernel/debug/duo2-kmkey/authkey"

/*
 * Load FILE as NAME and hand it the auth-token key the way the stock HAL's
 * qsee_km_get_encapsulated_key() does: keymaster64's answer to
 * KEYMASTER_GET_AUTH_TOKEN_KEY (fingerprint), read from the kmkey debug
 * module (kmkey/kmkey.c: { s32 status, u32 length, the encapsulated key }),
 * then target 3, command 5: { u32 target, u32 command, u32 length, key }.
 * Prints statuses and the key's length, never the key. Releases everything.
 */
static void authkey(struct qcomtee_object *root, struct qcomtee_object *env, const char *path,
                    const char *name) {
    struct qcomtee_object *loader, *app;
    uint8_t ans[8 + 960], *cmd;
    int32_t km_status, status = 0;
    uint32_t len;
    ssize_t n;
    int fd, ret;

    app = load_ta(env, path, name, &loader);
    if (!app) goto out;
    if (get_build_info(root, app)) goto out_app;

    fd = open(KMKEY_PATH, O_RDONLY);
    if (fd < 0) {
        printf("%s: %s\n", KMKEY_PATH, strerror(errno));
        goto out_app;
    }
    n = read(fd, ans, sizeof(ans));
    close(fd);
    if (n < 8) {
        printf("%s: short read (%zd)\n", KMKEY_PATH, n);
        goto out_app;
    }
    km_status = *(int32_t *)ans;
    len = *(uint32_t *)(ans + 4);
    printf("keymaster64 GET_AUTH_TOKEN_KEY: status %d, encapsulated key %u bytes\n", km_status,
           len);
    if (km_status || !len || len + 8 != (size_t)n) goto out_wipe;

    cmd = calloc(1, 12 + len);
    if (!cmd) goto out_wipe;
    *(uint32_t *)(cmd + 0) = 3; /* target */
    *(uint32_t *)(cmd + 4) = 5; /* command: set the auth-token key */
    *(uint32_t *)(cmd + 8) = len;
    memcpy(cmd + 12, ans + 8, len);
    ret = ta_send(root, app, cmd, 12 + len, &status);
    printf("sendRequest(set auth-token key, 3/5): result %d, TA status %d (0x%08x)\n", ret, status,
           (uint32_t)status);
    explicit_bzero(cmd, 12 + len);
    free(cmd);
out_wipe:
    explicit_bzero(ans, sizeof(ans));
out_app:
    qcomtee_object_refs_dec(app);
out:
    if (loader) qcomtee_object_refs_dec(loader);
}

/* lookupTA only: is NAME loaded? Releases what it gets. */
static void lookup(struct qcomtee_object *env, const char *name) {
    struct qcomtee_object *loader;
    struct qcomtee_param p[2];
    qcomtee_result_t result = 0;
    int ret;

    loader = open_service(env, 122);
    if (!loader) return;
    p[0].attr = QCOMTEE_UBUF_INPUT;
    p[0].ubuf.addr = (void *)name;
    p[0].ubuf.size = strlen(name);
    p[1].attr = QCOMTEE_OBJREF_OUTPUT;
    ret = qcomtee_object_invoke(loader, 2, p, 2, &result);
    printf("IQSEEComCompatAppLoader.lookupTA(%s): ioctl %d, result %d (%s)\n", name, ret, result,
           !ret && !result ? "LOADED" : "not loaded");
    if (!ret && !result) qcomtee_object_refs_dec(p[1].object);
    qcomtee_object_refs_dec(loader);
}

int main(int argc, char **argv) {
    struct tee_ioctl_version_data v = { 0 };
    struct qcomtee_object *root, *env;
    int fd;

    setvbuf(stdout, NULL, _IONBF, 0);
    if (argc < 2) {
        fprintf(stderr, "usage: fpprobe info | load3 FILE | load122 FILE NAME\n");
        return 2;
    }
    fd = open(DEV_TEE, O_RDWR);
    if (fd < 0) {
        printf("%s: %s\n", DEV_TEE, strerror(errno));
        return 1;
    }
    printf("TEE_IOC_VERSION: %d, impl_id %u (QTEE is %u), gen_caps 0x%x\n",
           ioctl(fd, TEE_IOC_VERSION, &v), v.impl_id, TEE_IMPL_ID_QTEE, v.gen_caps);
    close(fd);

    if (!strcmp(argv[1], "info5")) env_op = 5;
    root = get_root();
    if (!root) return 1;
    env = get_client_env(root);
    if (!env) {
        qcomtee_object_refs_dec(root);
        return 1;
    }
    if (!strcmp(argv[1], "info") || !strcmp(argv[1], "info5"))
        info(env);
    else if (!strcmp(argv[1], "buildinfo") && argc == 4)
        buildinfo(root, env, argv[2], argv[3]);
    else if (!strcmp(argv[1], "authkey") && argc == 4)
        authkey(root, env, argv[2], argv[3]);
    else if (!strcmp(argv[1], "lookup") && argc == 3)
        lookup(env, argv[2]);
    else if (!strcmp(argv[1], "load3") && argc == 3)
        load3(env, argv[2]);
    else if (!strcmp(argv[1], "load122") && argc == 4)
        load122(env, argv[2], argv[3]);
    else
        printf("unknown command\n");
    qcomtee_object_refs_dec(env);
    qcomtee_object_refs_dec(root);
    return 0;
}
