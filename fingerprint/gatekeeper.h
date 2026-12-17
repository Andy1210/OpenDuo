// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * gatekeeper: a hardware auth token (HAT) from keymaster64's gatekeeper for
 * fpcrel's enrolment, under one synthetic gatekeeper uid that Android never
 * uses, with a random secret that only root reads. See fingerprint/README.md,
 * "Gatekeeper and the RPMB listener".
 */
#ifndef GATEKEEPER_H
#define GATEKEEPER_H

#include <stdint.h>

#define GK_HAT_LEN 69

/* The HAT for CHALLENGE: gatekeeper verify (enroll first when DIRFD holds no
 * handle yet, and again when gatekeeper refuses the handle: its record of
 * the uid is gone, as after an Android factory reset). SENSOR is /dev/fpc1020 (the kernel passes the command to
 * keymaster64 and serves TrustZone's RPMB listener); DIRFD the state
 * directory (root's, 0700). 0 = ok. */
int gk_hat(int sensor, int dirfd, uint64_t challenge, uint8_t hat[GK_HAT_LEN]);

/* Remove the synthetic uid from gatekeeper (delete_user) and our secret and
 * handle files. 0 = keymaster answered (the uid removed, or not known any
 * more) and the files are gone; -1 = no answer, the files stay. */
int gk_forget(int sensor, int dirfd);

#endif /* GATEKEEPER_H */
