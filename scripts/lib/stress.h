/* SPDX-License-Identifier: MIT */
/*
 * For the programs that make random calls to a codec: a generator of random
 * numbers, a log that is on the disk before each call, and the calls of V4L2.
 */
#ifndef STRESS_H
#define STRESS_H

#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include <errno.h>
#include <fcntl.h>
#include <linux/videodev2.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define OUT_Q V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE
#define CAP_Q V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE
#define NBUF 8
#define NCLIENT 4
/* Buffers of one client; vb2's memory is charged to nobody */
#define BUDGET (128u << 20)
#define ARRAY(a) (sizeof(a) / sizeof(*(a)))

struct client {
  int fd;
  uint32_t size[2]; /* sizeimage as the driver said, 0: OUTPUT, 1: CAPTURE */
  uint32_t len[2];
  int count[2];
  uint32_t memory[2];
};

static uint64_t rng;
static int logfd = -1, dry, chan;
static const char *node;
static char nodebuf[64];
/* The number in the time stamp of the last buffer that was queued, dequeued */
static uint32_t queued_stamp, dequeued_stamp;

static inline uint32_t
rnd(uint32_t n) { /* xorshift64*: the same on every libc */
  rng ^= rng >> 12;
  rng ^= rng << 25;
  rng ^= rng >> 27;
  return n ? (uint32_t)((rng * 2685821657736338717ull) >> 33) % n : 0;
}

static inline void note(const char *fmt, ...) {
  char line[256], text[200];
  struct timespec t;
  va_list ap;
  int n;

  va_start(ap, fmt);
  vsnprintf(text, sizeof(text), fmt, ap);
  va_end(ap);
  /* The clock of the kernel's messages */
  clock_gettime(CLOCK_MONOTONIC, &t);
  n = snprintf(line, sizeof(line), "%d %s @%ld.%06ld\n", chan, text,
               (long)t.tv_sec, t.tv_nsec / 1000);
  if (write(logfd, line, n) != n || fdatasync(logfd)) {
    if (errno == EINVAL || errno == EROFS) /* a pipe or a terminal */
      return;
    perror("log");
    _exit(2);
  }
}

/* The answer is not synced: it is worth less than the time */
static inline int call(int fd, unsigned long req, void *arg) {
  char line[64];
  int r, n;

  if (dry)
    return 0;
  r = ioctl(fd, req, arg) ? -errno : 0;
  n = snprintf(line, sizeof(line), "%d  = %d\n", chan, r);
  if (write(logfd, line, n) != n)
    _exit(2);
  return r;
}

static inline int open_node(void) {
  note("open");
  if (dry)
    return 100;
  return open(node, O_RDWR | O_NONBLOCK | O_CLOEXEC);
}

static inline void close_node(struct client *c) {
  if (c->fd < 0)
    return;
  note("close");
  if (!dry)
    close(c->fd);
  memset(c, 0, sizeof(*c));
  c->fd = -1;
}

static inline int set_format(struct client *c, int q, uint32_t w, uint32_t h,
                             uint32_t pix) {
  struct v4l2_format f = {.type = q ? CAP_Q : OUT_Q};
  int r;

  f.fmt.pix_mp.width = w;
  f.fmt.pix_mp.height = h;
  f.fmt.pix_mp.pixelformat = pix;
  f.fmt.pix_mp.num_planes = 1;
  note("S_FMT %s %ux%u %.4s", q ? "cap" : "out", w, h, (char *)&pix);
  r = call(c->fd, VIDIOC_S_FMT, &f);
  if (dry)
    f.fmt.pix_mp.plane_fmt[0].sizeimage = 460800;
  if (!r)
    c->size[q] = f.fmt.pix_mp.plane_fmt[0].sizeimage;
  /* What is set on OUTPUT changes the other one, too */
  f.type = CAP_Q;
  if (!r && !q && !dry && !ioctl(c->fd, VIDIOC_G_FMT, &f))
    c->size[1] = f.fmt.pix_mp.plane_fmt[0].sizeimage;
  return r;
}

static inline int request(struct client *c, int q, uint32_t count,
                          uint32_t memory) {
  struct v4l2_requestbuffers r = {
      .count = count, .type = q ? CAP_Q : OUT_Q, .memory = memory};
  struct v4l2_plane plane = {0};
  struct v4l2_buffer b = {
      .type = r.type, .memory = memory, .length = 1, .m.planes = &plane};
  int ret;

  if ((uint64_t)c->size[q] * count > BUDGET / 2)
    count = r.count = BUDGET / 2 / c->size[q];
  note("REQBUFS %s %u memory %u", q ? "cap" : "out", count, memory);
  ret = call(c->fd, VIDIOC_REQBUFS, &r);
  c->count[q] = ret ? 0 : (int)r.count;
  c->memory[q] = memory;
  c->len[q] = 0;
  if (!ret && c->count[q] && !dry && !ioctl(c->fd, VIDIOC_QUERYBUF, &b))
    c->len[q] = plane.length;
  return ret;
}

static inline int create(struct client *c, int q, uint32_t count,
                         uint32_t size) {
  struct v4l2_create_buffers r = {.count = count, .memory = V4L2_MEMORY_MMAP};
  int ret;

  r.format.type = q ? CAP_Q : OUT_Q;
  if (!dry && ioctl(c->fd, VIDIOC_G_FMT, &r.format))
    return -errno;
  if (size)
    r.format.fmt.pix_mp.plane_fmt[0].sizeimage = size;
  size = r.format.fmt.pix_mp.plane_fmt[0].sizeimage;
  if (c->count[q] + count > NBUF || (uint64_t)size * NBUF > BUDGET / 2)
    return -ENOMEM;
  note("CREATE_BUFS %s %u of %u", q ? "cap" : "out", count, size);
  ret = call(c->fd, VIDIOC_CREATE_BUFS, &r);
  if (!ret) {
    c->count[q] += r.count;
    c->memory[q] = V4L2_MEMORY_MMAP;
    if (!c->len[q] || size < c->len[q])
      c->len[q] = size;
  }
  return ret;
}

static inline int stream(struct client *c, int q, int on) {
  int type = q ? CAP_Q : OUT_Q;

  note("STREAM%s %s", on ? "ON" : "OFF", q ? "cap" : "out");
  return call(c->fd, on ? VIDIOC_STREAMON : VIDIOC_STREAMOFF, &type);
}

static inline int queue(struct client *c, int q, int index, uint32_t used,
                        uint32_t offset, int dmabuf) {
  struct v4l2_plane plane = {.bytesused = q ? 0 : used, .data_offset = offset};
  struct v4l2_buffer b = {.type = q ? CAP_Q : OUT_Q,
                          .index = index,
                          .memory = c->memory[q],
                          .length = 1,
                          .m.planes = &plane};

  plane.length = c->len[q];
  if (c->memory[q] == V4L2_MEMORY_DMABUF) {
    plane.m.fd = dmabuf;
    plane.length = 0;
  }
  b.timestamp.tv_sec = ++queued_stamp / 30;
  b.timestamp.tv_usec = queued_stamp % 30 * 33333;
  note("QBUF %s %d used %u offset %u", q ? "cap" : "out", index, used, offset);
  return call(c->fd, VIDIOC_QBUF, &b);
}

/* The index, or -errno; *used gets the length of the data */
static inline int dequeue(struct client *c, int q, uint32_t *used,
                          uint32_t *flags) {
  struct v4l2_plane plane = {0};
  struct v4l2_buffer b = {.type = q ? CAP_Q : OUT_Q,
                          .memory = c->memory[q],
                          .length = 1,
                          .m.planes = &plane};

  if (dry || ioctl(c->fd, VIDIOC_DQBUF, &b))
    return dry ? -EAGAIN : -errno;
  if (used)
    *used = plane.bytesused;
  if (flags)
    *flags = b.flags;
  dequeued_stamp = b.timestamp.tv_sec * 30 + b.timestamp.tv_usec / 33333;
  return b.index;
}

static inline void rest(int ms) {
  if (!dry)
    usleep(ms * 1000);
}

/* 1 to NCLIENT processes at once; some are killed in the middle */
static inline void random_clients(void (*random_client)(uint64_t seed,
                                                        int calls)) {
  int n = 1 + rnd(NCLIENT), i, status, victim = rnd(3) ? -1 : (int)rnd(n);
  int after = 20 + rnd(1500), calls = 20 + rnd(150);
  uint64_t seeds[NCLIENT];
  pid_t pid[NCLIENT];

  for (i = 0; i < n; i++)
    seeds[i] = rng ^ ((uint64_t)rnd(0x7fffffff) << 20);
  note("%d clients, %d calls each, kill %d after %d ms", n, calls, victim,
       after);
  for (i = 0; i < n; i++) {
    pid[i] = fork();
    if (pid[i])
      continue;
    alarm(60);
    chan = i + 1;
    random_client(seeds[i], calls);
    _exit(0);
  }
  if (victim >= 0 && pid[victim] > 0) {
    rest(after);
    note("kill client %d", victim + 1);
    kill(pid[victim], SIGKILL);
  }
  for (i = 0; i < n; i++)
    if (pid[i] > 0)
      waitpid(pid[i], &status, 0);
}

static inline int find_node(const char *want) {
  char name[64], path[64];
  int i;
  FILE *f;

  for (i = 0; i < 64; i++) {
    snprintf(path, sizeof(path), "/sys/class/video4linux/video%d/name", i);
    f = fopen(path, "r");
    if (!f)
      continue;
    if (!fgets(name, sizeof(name), f))
      name[0] = 0;
    fclose(f);
    if (strncmp(name, want, strlen(want)))
      continue;
    snprintf(nodebuf, sizeof(nodebuf), "/dev/video%d", i);
    node = nodebuf;
    return 0;
  }
  return -1;
}

static inline double now(void) {
  struct timespec t;

  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

#endif
