// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * duo2-fingerprintd: a thin command-line front end over fpc_tee (fpc_tee.h),
 * the reusable engine for the Surface Duo 2's fingerprint reader (the FPC
 * "fpcrel" TA in QTEE). The same engine is meant to be embedded in the planned
 * libfprint match-on-sensor driver inside fprintd; here it only prints what
 * the engine reports, one line per event.
 *
 *   duo2-fingerprintd [--fs] info TA_DIR
 *   duo2-fingerprintd [--fs] wait-finger|wait-finger-up TA_DIR SECONDS
 *   duo2-fingerprintd [--fs] capture TA_DIR SECONDS [TOUCHES]
 *   duo2-fingerprintd [--fs] enrol TA_DIR FS_DIR ID
 *   duo2-fingerprintd [--fs] identify TA_DIR FS_DIR SECONDS
 *   duo2-fingerprintd [--fs] list FS_DIR
 *   duo2-fingerprintd [--fs] db-check TA_DIR FS_DIR
 *   duo2-fingerprintd [--fs] delete FS_DIR ID
 *   duo2-fingerprintd [--fs] authorize TA_DIR FS_DIR
 *   duo2-fingerprintd gatekeeper-forget TA_DIR FS_DIR
 *   duo2-fingerprintd [--fs] reopen TA_DIR COUNT
 *
 * TA_DIR holds the TA as the phone's modem partition has it (fpcrel.mdt and
 * fpcrel.b00 ...; read-only with mcopy, see README.md). FS_DIR (root's, 0700)
 * is the state directory: the template database, gatekeeper's secret and
 * handle, and the file service (--fs). db-check moves the database both
 * ways with no finger (load, store it from the TA, load the stored file
 * again; an empty database when there is none yet). authorize runs the enrolment token
 * alone (no finger): fpcrel's challenge, gatekeeper's token, fpcrel's check.
 * gatekeeper-forget removes OpenDuo's one gatekeeper uid and its files.
 * reopen opens and closes the reader COUNT times in one process (as fprintd
 * does at each Claim / Release) and prints the process's descriptors and
 * threads after each close: they must not grow.
 * Fingerprint data, the gatekeeper secret, handle and token never leave the
 * phone and are never logged.
 */
#include <dirent.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "fpc_tee.h"

#define DEFAULT_TA_DIR "/run/duo2-fp"

/* The English instruction for each event: the same text Android shows, and the
 * text in the README mapping table. The libfprint driver uses the FpDeviceRetry
 * / FpDeviceError in that table; here we only print. */
static const char *event_text(fpc_event ev) {
    switch (ev) {
        case FPC_CAPTURE_GOOD: return "image captured";
        case FPC_RETRY_INSUFFICIENT: return "Couldn't read it. Clean the sensor and try again.";
        case FPC_RETRY_PARTIAL:
            return "Partial fingerprint detected. Center your finger and try again.";
        case FPC_RETRY_TOO_FAST: return "You removed your finger too fast. Hold it on the sensor.";
        case FPC_RETRY_IMAGER_DIRTY: return "The sensor is dirty. Clean it and try again.";
        case FPC_RETRY_TRY_AGAIN: return "Couldn't process it. Try again.";
        case FPC_WAIT_FINGER_UP: return "Lift your finger, then touch the sensor.";
        case FPC_ENROL_PROGRESS: return "Keep touching the sensor.";
        case FPC_ENROL_DONE: return "Fingerprint enrolled.";
        case FPC_MATCH: return "Fingerprint recognized.";
        case FPC_NO_MATCH: return "Not recognized. Try again.";
        case FPC_TIMEOUT: return "No finger detected. Timed out.";
        case FPC_ERROR_HW: return "The fingerprint hardware is unavailable.";
        case FPC_ERROR_NO_SPACE: return "No room for another fingerprint.";
        case FPC_ERROR_AUTH_REQUIRED:
            return "Fingerprint NOT saved: the enrolment was not authorised (no accepted "
                   "gatekeeper token).";
        case FPC_FINGER_NEEDED: return "Touch the sensor.";
        case FPC_FINGER_DOWN: return "Reading...";
    }
    return "?";
}

static void on_event(void *user, fpc_event ev, int remaining, uint32_t finger_id) {
    (void)user;
    if (ev == FPC_ENROL_PROGRESS && remaining > 0)
        printf("[%s] %s (at most %d more)\n", fpc_event_name(ev), event_text(ev), remaining);
    else if (ev == FPC_MATCH)
        printf("[%s] %s (finger id %u)\n", fpc_event_name(ev), event_text(ev), finger_id);
    else
        printf("[%s] %s\n", fpc_event_name(ev), event_text(ev));
}

/* Entries in a /proc/self directory (descriptors, threads), or -1. */
static int count_entries(const char *path) {
    struct dirent *e;
    DIR *d = opendir(path);
    int n = 0;

    if (!d) return -1;
    while ((e = readdir(d)))
        if (e->d_name[0] != '.') n++;
    closedir(d);
    return n - 1; /* the opendir's own descriptor, or the counting thread */
}

static void usage(void) {
    fprintf(stderr, "usage: duo2-fingerprintd [--fs] info TA_DIR\n"
                    "       duo2-fingerprintd [--fs] wait-finger|wait-finger-up TA_DIR SECONDS\n"
                    "       duo2-fingerprintd [--fs] capture TA_DIR SECONDS [TOUCHES]\n"
                    "       duo2-fingerprintd [--fs] enrol TA_DIR FS_DIR [SECONDS]\n"
                    "       duo2-fingerprintd [--fs] identify TA_DIR FS_DIR SECONDS\n"
                    "       duo2-fingerprintd [--fs] list FS_DIR\n"
                    "       duo2-fingerprintd [--fs] db-check TA_DIR FS_DIR\n"
                    "       duo2-fingerprintd [--fs] delete FS_DIR ID\n"
                    "       duo2-fingerprintd [--fs] authorize TA_DIR FS_DIR\n"
                    "       duo2-fingerprintd gatekeeper-forget TA_DIR FS_DIR\n"
                    "       duo2-fingerprintd [--fs] reopen TA_DIR COUNT\n");
}

int main(int argc, char **argv) {
    fpc_tee *t = NULL;
    const char *cmd, *ta_dir = NULL, *fs_dir = NULL;
    int with_fs = 0, rc = 1, seconds = 10, touches = 3, r;
    uint32_t id = 0;

    setvbuf(stdout, NULL, _IOLBF, 0);
    if (argc > 1 && !strcmp(argv[1], "--fs")) {
        with_fs = 1;
        argv++;
        argc--;
    }
    cmd = argc > 1 ? argv[1] : "";
    if (argc == 3 && !strcmp(cmd, "info")) {
        ta_dir = argv[2];
    } else if (argc == 4 && (!strcmp(cmd, "wait-finger") || !strcmp(cmd, "wait-finger-up"))) {
        ta_dir = argv[2];
        if (atoi(argv[3]) > 0) seconds = atoi(argv[3]);
    } else if ((argc == 4 || argc == 5) && !strcmp(cmd, "capture")) {
        ta_dir = argv[2];
        if (atoi(argv[3]) > 0) seconds = atoi(argv[3]);
        if (argc == 5 && atoi(argv[4]) > 0) touches = atoi(argv[4]);
    } else if ((argc == 4 || argc == 5) && !strcmp(cmd, "enrol")) {
        ta_dir = argv[2];
        fs_dir = argv[3];
        seconds = argc == 5 && atoi(argv[4]) > 0 ? atoi(argv[4]) : 60; /* per touch */
    } else if (argc == 5 && !strcmp(cmd, "identify")) {
        ta_dir = argv[2];
        fs_dir = argv[3];
        if (atoi(argv[4]) > 0) seconds = atoi(argv[4]);
    } else if (argc == 3 && !strcmp(cmd, "list")) {
        ta_dir = DEFAULT_TA_DIR;
        fs_dir = argv[2];
    } else if (argc == 4 && !strcmp(cmd, "delete")) {
        ta_dir = DEFAULT_TA_DIR;
        fs_dir = argv[2];
        id = strtoul(argv[3], NULL, 0);
    } else if (argc == 4 && (!strcmp(cmd, "authorize") || !strcmp(cmd, "db-check") ||
                             (!with_fs && !strcmp(cmd, "gatekeeper-forget")))) {
        /* authorize --fs: as fprintd's driver runs it, with the file service */
        ta_dir = argv[2];
        fs_dir = argv[3];
    } else if (argc == 4 && !strcmp(cmd, "reopen")) {
        int i, n = atoi(argv[3]);

        umask(077);
        printf("before: %d descriptors, %d other threads\n", count_entries("/proc/self/fd"),
               count_entries("/proc/self/task"));
        for (i = 1; i <= n; i++) {
            if (fpc_tee_open(&t, argv[2], NULL, with_fs)) return 1;
            fpc_tee_close(t);
            printf("open/close %d: %d descriptors, %d other threads\n", i,
                   count_entries("/proc/self/fd"), count_entries("/proc/self/task"));
        }
        return 0;
    } else {
        usage();
        return 2;
    }

    umask(077);
    if (fpc_tee_open(&t, ta_dir, fs_dir, with_fs)) return 1;
    fpc_tee_set_callback(t, on_event, NULL);
    rc = 0;

    if (!strcmp(cmd, "info")) {
        /* fpc_tee_open already ran the HAL's open sequence. */
    } else if (!strcmp(cmd, "wait-finger")) {
        if (fpc_tee_wait_finger(t, seconds) < 0) rc = 1;
    } else if (!strcmp(cmd, "wait-finger-up")) {
        r = fpc_tee_wait_finger_up(t, seconds);
        printf("wait-finger-up: %s\n", r > 0    ? "the sensor is free"
                                       : r == 0 ? "still touched"
                                                : "failed");
        if (r < 0) rc = 1;
    } else if (!strcmp(cmd, "capture")) {
        r = fpc_tee_capture(t, seconds, touches);
        if (r < 0 && r != -11 /* -EAGAIN */) rc = 1;
    } else if (!strcmp(cmd, "list")) {
        uint32_t ids[64];
        int i, count = fpc_tee_list(t, ids, 25);

        if (count < 0)
            rc = 1;
        else {
            printf("enrolled fingers: %d\n", count);
            for (i = 0; i < count; i++) printf("  finger id %u\n", ids[i]);
        }
    } else if (!strcmp(cmd, "db-check")) {
        r = fpc_tee_db_check(t);
        if (r < 0)
            rc = 1;
        else
            printf("db-check: stored and loaded again, %d fingers\n", r);
    } else if (!strcmp(cmd, "delete")) {
        if (fpc_tee_delete(t, id))
            rc = 1;
        else
            printf("deleted finger id %u\n", id);
    } else if (!strcmp(cmd, "identify")) {
        if (fpc_tee_identify(t, seconds, 3) < 0) rc = 1;
    } else if (!strcmp(cmd, "enrol")) {
        r = fpc_tee_enrol(t, &id, seconds);
        if (r)
            rc = 1;
        else
            printf("enrolled: finger id %u\n", id);
    } else if (!strcmp(cmd, "authorize")) {
        r = fpc_tee_authorize(t);
        printf("authorize: %s\n", r ? "NOT authorised" : "the enrolment token was accepted");
        if (r) rc = 1;
    } else if (!strcmp(cmd, "gatekeeper-forget")) {
        r = fpc_tee_gatekeeper_forget(t);
        printf("gatekeeper-forget: %s\n", r ? "failed" : "done");
        if (r) rc = 1;
    }

    fpc_tee_close(t);
    return rc;
}
