/* SPDX-License-Identifier: GPL-3.0-or-later */
/*
 * fpc_tee: the reusable engine for the Surface Duo 2's fingerprint reader (the
 * FPC "fpcrel" TA in QTEE). duo2-fingerprintd is a thin CLI over it; the
 * planned libfprint match-on-sensor driver embeds the same unit inside
 * fprintd. The engine reports what the finger must do through an event
 * callback; the caller turns each event into a message (the CLI prints it, the
 * libfprint driver raises an FpDeviceRetry / FpDeviceError and fprintd's
 * EnrollStatus). The event -> FpDeviceRetry/Error -> Android-text table is in
 * fingerprint/README.md. Fingerprint data never leaves the phone and is never
 * logged: only yes/no, a host-side finger id and sizes.
 */
#ifndef FPC_TEE_H
#define FPC_TEE_H

#include <stdint.h>

/* The events the engine raises. Each maps to one libfprint FpDeviceRetry or
 * FpDeviceError and to the English instruction Android shows (README.md). */
typedef enum {
    FPC_CAPTURE_GOOD = 0,   /* a usable image was taken */
    FPC_RETRY_INSUFFICIENT, /* image too poor: try again */
    FPC_RETRY_PARTIAL,      /* only part of the finger: center it */
    FPC_RETRY_TOO_FAST,     /* finger left too soon: hold it down longer */
    FPC_RETRY_IMAGER_DIRTY, /* clean the sensor */
    FPC_RETRY_TRY_AGAIN,    /* low quality: try again (vendor feedback) */
    FPC_WAIT_FINGER_UP,     /* the finger is still on: lift it, then touch again */
    FPC_ENROL_PROGRESS,     /* a touch was taken; remaining = how many more the
                               TA takes AT MOST (it ends sooner once it has enough) */
    FPC_ENROL_DONE,         /* enrolment finished and saved: finger_id */
    FPC_MATCH,              /* identify matched: finger_id */
    FPC_NO_MATCH,           /* identify did not match */
    FPC_TIMEOUT,            /* no finger within the time limit */
    FPC_ERROR_HW,           /* the sensor or TA failed */
    FPC_ERROR_NO_SPACE,     /* the template database is full */
    FPC_ERROR_AUTH_REQUIRED, /* no accepted gatekeeper token: nothing saved */
    FPC_FINGER_NEEDED,       /* armed: a touch is read now (libfprint: finger needed) */
    FPC_FINGER_DOWN          /* a finger landed: the capture runs (libfprint: present) */
} fpc_event;

/* A short stable name for an event (for logs and the README table). */
const char *fpc_event_name(fpc_event ev);

/* Where the engine's log lines go (each without its newline): stdout with a
 * time stamp when unset (the CLI); the libfprint driver hands them to GLib's
 * debug log. Process-wide. No line carries fingerprint data. */
void fpc_tee_set_log(void (*fn)(const char *line));

/* remaining: for FPC_ENROL_PROGRESS, the most touches still to come, else 0.
 * finger_id: for FPC_MATCH, the matched id, else 0. */
typedef void (*fpc_event_cb)(void *user, fpc_event ev, int remaining, uint32_t finger_id);

typedef struct fpc_tee fpc_tee;

/* Open/close the reader. ta_dir holds the joined TA (fpcrel.mdt + .bNN, read
 * from the modem partition); fs_dir (root's, 0700) is the state directory
 * (the template database, gatekeeper's secret and handle, the file service
 * in its subdirectory ta-files); NULL for the diagnostics; with_fs serves
 * the file-service listener. Open loads the TA, close unloads it; the QTEE
 * session under it (/dev/tee0, the file service once asked for) is opened
 * by the first open and kept until the process ends. */
int fpc_tee_open(fpc_tee **out, const char *ta_dir, const char *fs_dir, int with_fs);
void fpc_tee_close(fpc_tee *t);
void fpc_tee_set_callback(fpc_tee *t, fpc_event_cb cb, void *user);

/* Cancel the operation in progress from another thread: every wait for a
 * finger returns -ECANCELED at once, and the operation after it too, until
 * fpc_tee_cancel_clear(). The libfprint driver clears it before it starts
 * an operation and cancels from fprintd's main loop (EnrollStop/VerifyStop). */
void fpc_tee_cancel(fpc_tee *t);
void fpc_tee_cancel_clear(fpc_tee *t);

/* Diagnostics (no database): 1 = finger/down or up, 0 = timed out, <0 = error.
 * capture: 1 = an image, 0 = no finger in time, -EAGAIN = TOUCHES refused
 * touches (each one's retry event raised). */
int fpc_tee_wait_finger(fpc_tee *t, int seconds);
int fpc_tee_wait_finger_up(fpc_tee *t, int seconds);
int fpc_tee_capture(fpc_tee *t, int seconds, int touches);

/* The database operations. list returns the count (>= 0) and fills ids;
 * delete returns 0 or < 0 (when the TA refuses the stored database, delete
 * replaces it with an empty one: no finger in it can match again); clear
 * replaces whatever is stored with an empty database (0 or < 0). db_check
 * (no finger) loads the database, stores it from the TA and loads the
 * stored file again: the count (>= 0) or < 0.
 *
 * enrol: 0 = saved (*new_id, if not NULL, is the finger id the TA gave it),
 * 1 = no accepted gatekeeper token (FPC_ERROR_AUTH_REQUIRED), -ETIMEDOUT = no
 * touch for SECONDS (it waits that long for each touch), -ECANCELED, other
 * < 0 = an error. A refused touch raises its retry event and enrolment goes
 * on.
 *
 * identify: 0 = matched or not (FPC_MATCH with the finger id, or
 * FPC_NO_MATCH), -ETIMEDOUT = no finger within SECONDS, -EAGAIN = TOUCHES
 * refused touches (their retry events raised), -ECANCELED, other < 0 = an
 * error. A finger already on the sensor is read at once; after a capture
 * that had a finger the next identify waits for it to go up first. The
 * match is raised before the TA's template update and its store, which
 * still run before identify returns.
 *
 * The database stays in the TA between operations (a load only when the
 * stored file and the TA's copy may differ). */
int fpc_tee_list(fpc_tee *t, uint32_t *ids, int max);
int fpc_tee_db_check(fpc_tee *t);
int fpc_tee_delete(fpc_tee *t, uint32_t id);
int fpc_tee_clear(fpc_tee *t);
int fpc_tee_enrol(fpc_tee *t, uint32_t *new_id, int seconds);
int fpc_tee_identify(fpc_tee *t, int seconds, int touches);

/* The enrolment token on its own (enrol runs it first): fpcrel's pre-enrol
 * challenge, gatekeeper's token for it, fpcrel's check (3/3). 0 = accepted.
 * gatekeeper_forget removes OpenDuo's one gatekeeper uid and its files. Both
 * need fs_dir. */
int fpc_tee_authorize(fpc_tee *t);
int fpc_tee_gatekeeper_forget(fpc_tee *t);

#endif /* FPC_TEE_H */
