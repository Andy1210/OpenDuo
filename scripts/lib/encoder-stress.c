/* SPDX-License-Identifier: MIT */
/*
 * encoder-stress [-n] [-d NODE] [-o WORD] LEVEL SEED SECONDS LOG: random calls
 * to a V4L2 encoder, as an app without rights could make them. LEVEL and SEED
 * decide about the calls (and the answers of the driver, a little: a client
 * that could not open the node tries that again first).
 *
 *   valid    whole encodes as they should be: random sizes, codecs, lengths
 *   controls the same with random controls, each within its range, but none
 *            that asks for layers or long term references (or B pictures, on
 *            a driver that offers them): these need larger buffers, and
 *            too small ones may reset the phone
 *   layers   the same with those too
 *   cases    50 stops and starts, the reset of the V4L2 API, larger pictures
 *            and another codec on the open node, V4L2_ENC_CMD_START after a
 *            drain, controls and commands from a second process while a queue
 *            starts and stops, once (SECONDS does not count)
 *   odd      the calls in any order with values a careless client could send;
 *            clients that are killed, several at once
 *   hostile  sizes, offsets, buffers and formats chosen to do harm, noise
 *            instead of the picture (and of what describes a compressed one)
 *
 * A line in LOG, synced to the disk, comes BEFORE each call: after a reset of
 * the phone the last line is the call that did it. After each client a plain
 * encode of 10 pictures has to work (the video core may need a moment to
 * recover from a crash of its firmware). -n: no device, print the calls only.
 * -d: this node instead of the iris encoder (for a test driver on a PC). -o:
 * only the controls with WORD in the name.
 *
 * Exit 0: done; 1: the plain encode did not work any more; 2: usage, no device.
 */
#include "stress.h"

#define NCTRL 128
enum level { VALID, CONTROLS, LAYERS, CASES, ODD, HOSTILE };

static enum level level;
static uint32_t codecs[8], ncodec;
static struct v4l2_queryctrl ctrls[NCTRL];
static int nctrl;
static const char *only = "";

static int select_crop(struct client *c, uint32_t w, uint32_t h) {
  struct v4l2_selection s = {.type = V4L2_BUF_TYPE_VIDEO_OUTPUT,
                             .target = V4L2_SEL_TGT_CROP,
                             .r = {0, 0, w, h}};

  note("S_SELECTION %ux%u", w, h);
  return call(c->fd, VIDIOC_S_SELECTION, &s);
}

static int set_rate(struct client *c, int q, uint32_t num, uint32_t den) {
  struct v4l2_streamparm p = {.type = q ? CAP_Q : OUT_Q};

  p.parm.capture.timeperframe = (struct v4l2_fract){num, den};
  note("S_PARM %s %u/%u", q ? "cap" : "out", num, den);
  return call(c->fd, VIDIOC_S_PARM, &p);
}

static int command(struct client *c, uint32_t cmd) {
  struct v4l2_encoder_cmd e = {.cmd = cmd};

  note("ENCODER_CMD %u", cmd);
  return call(c->fd, VIDIOC_ENCODER_CMD, &e);
}

/* The controls that change what the firmware needs memory for */
static int needs_memory(const struct v4l2_queryctrl *q) {
  switch (q->id) {
  case V4L2_CID_MPEG_VIDEO_B_FRAMES:
  case V4L2_CID_MPEG_VIDEO_LTR_COUNT:
  case V4L2_CID_MPEG_VIDEO_FRAME_LTR_INDEX:
  case V4L2_CID_MPEG_VIDEO_USE_LTR_FRAMES:
    return 1;
  }
  return strcasestr((const char *)q->name, "layer") ||
         strcasestr((const char *)q->name, "hier");
}

static int random_control(struct client *c) {
  const struct v4l2_queryctrl *q;
  struct v4l2_control v;
  uint32_t range;

  if (!nctrl)
    return 0;
  q = &ctrls[rnd(nctrl)];
  if (level < LAYERS && needs_memory(q))
    return 0;
  range = (uint32_t)q->maximum - (uint32_t)q->minimum;
  v.id = q->id;
  switch (rnd(level < ODD ? 3 : 5)) {
  case 0:
    v.value = q->default_value;
    break;
  case 1:
    v.value = rnd(2) ? q->minimum : q->maximum;
    break;
  case 4:
    v.value = (int32_t)(rnd(0x7fffffff) << 1);
    break;
  default:
    v.value =
        (int32_t)((uint32_t)q->minimum +
                  (range == UINT32_MAX
                       ? rnd(0x7fffffff)
                       : rnd(range > 0x7ffffffe ? 0x7fffffff : range + 1)));
  }
  note("S_CTRL %s = %d", q->name, v.value);
  return call(c->fd, VIDIOC_S_CTRL, &v);
}

/* A whole encode as it should be. 0: every picture came back */
static int encode(uint32_t w, uint32_t h, uint32_t codec, int frames,
                  int fancy) {
  struct client c = {.fd = -1};
  int i, q, r, sent = 0, got = 0, loops = 0, out[NBUF], nout = 0;
  uint32_t used = 0, flags = 0;

  c.fd = open_node();
  if (c.fd < 0)
    return -errno;
  r = set_format(&c, 1, w, h, codec);
  if (!r)
    r = set_format(&c, 0, w, h, V4L2_PIX_FMT_NV12);
  if (!r && fancy)
    r = select_crop(&c, w & ~1, h & ~1);
  if (!r)
    r = set_rate(&c, 1, 1, 30);
  if (r == -ENOTTY) /* a test driver without it */
    r = 0;
  for (i = fancy && (level == CONTROLS || level == LAYERS) ? 1 + rnd(4) : 0;
       !r && i > 0; i--) {
    r = random_control(&c);
    if (r == -EINVAL) /* an entry of a menu that the driver leaves out */
      r = 0;
  }
  for (q = 0; !r && q < 2; q++)
    r = request(&c, q, 4, V4L2_MEMORY_MMAP);
  for (i = 0; !r && i < c.count[1]; i++)
    r = queue(&c, 1, i, 0, 0, -1);
  for (i = 0; i < c.count[0] && i < NBUF; i++)
    out[nout++] = i;
  if (!r)
    r = stream(&c, 0, 1);
  if (!r)
    r = stream(&c, 1, 1);
  while (!r && !dry && !(flags & V4L2_BUF_FLAG_LAST)) {
    struct pollfd p = {.fd = c.fd, .events = POLLIN | POLLOUT};

    while (!r && nout && sent < frames) {
      r = queue(&c, 0, out[--nout], c.size[0], 0, -1);
      if (!r && ++sent == frames)
        r = command(&c, V4L2_ENC_CMD_STOP);
    }
    if (r)
      break;
    p.events = POLLIN | (nout || sent == frames ? 0 : POLLOUT);
    if (poll(&p, 1, 3000) <= 0 || ++loops > 5000)
      r = -ETIMEDOUT;
    else if (p.revents & POLLERR)
      r = -EIO;
    if (r)
      break;
    while ((i = dequeue(&c, 0, NULL, NULL)) >= 0 && nout < NBUF)
      out[nout++] = i;
    i = dequeue(&c, 1, &used, &flags);
    if (i >= 0) {
      got += used > 0;
      if (!(flags & V4L2_BUF_FLAG_LAST))
        r = queue(&c, 1, i, 0, 0, -1);
    }
  }
  close_node(&c);
  /* With a control the encoder may skip pictures */
  if (!r && !dry && got != frames &&
      ((level != CONTROLS && level != LAYERS) || !fancy || !got))
    r = -EIO;
  if (r)
    note("encode %ux%u: sent %d got %d: %s", w, h, sent, got, strerror(-r));
  return r;
}

/* --- cases --- */

/* Both queues with their buffers, not started. The size is that of the stream
 */
static int prepare(struct client *c, uint32_t w, uint32_t h, uint32_t codec) {
  int q, r = set_format(c, 1, w, h, codec);

  if (!r)
    r = set_format(c, 0, w, h, V4L2_PIX_FMT_NV12);
  for (q = 0; !r && q < 2; q++)
    r = request(c, q, 4, V4L2_MEMORY_MMAP);
  return r;
}

static int start_queue(struct client *c, int q) {
  int i, r = 0;

  for (i = 0; !r && q && i < c->count[1]; i++)
    r = queue(c, 1, i, 0, 0, -1);
  return r ? r : stream(c, q, 1);
}

/*
 * Encode so many pictures, all OUTPUT buffers are the client's at the start.
 * and at the end again: the last one can come back after its coded picture.
 * With "stop" to the end of a drain. The stream comes from both queues only.
 */
static int last_index; /* the buffer with V4L2_BUF_FLAG_LAST */

static int pump(struct client *c, int frames, int stop) {
  int unused[NBUF], n = 0, all, sent = 0, got = 0, i, r = 0;
  double since = now();
  uint32_t used = 0, flags = 0;

  while (n < c->count[0] && n < NBUF)
    unused[n] = n, n++;
  all = n;
  while (!r && !dry &&
         (n < all || got < frames || (stop && !(flags & V4L2_BUF_FLAG_LAST)))) {
    struct pollfd p = {.fd = c->fd, .events = POLLIN};

    while (!r && n && sent < frames) {
      r = queue(c, 0, unused[--n], c->size[0], 0, -1);
      if (!r && ++sent == frames && stop)
        r = command(c, V4L2_ENC_CMD_STOP);
    }
    if (r)
      break;
    poll(&p, 1, 100);
    while (n < NBUF && (i = dequeue(c, 0, NULL, NULL)) >= 0)
      unused[n++] = i;
    i = dequeue(c, 1, &used, &flags);
    if (i >= 0) {
      since = now();
      got += used > 0;
      last_index = i;
      if (!(flags & V4L2_BUF_FLAG_LAST))
        r = queue(c, 1, i, 0, 0, -1);
    } else if (now() - since > 8) {
      r = -ETIMEDOUT;
    } else {
      usleep(1000);
    }
  }
  if (!r && !dry && got != frames)
    r = -EIO;
  if (r)
    note("sent %d of %d, got %d: %s", sent, frames, got, strerror(-r));
  return r;
}

/* Start, a few pictures, stop: "which" says what is stopped, 1 OUTPUT, 2
 * CAPTURE */
static int rounds(int n, int which, int stop) {
  struct client c = {.fd = open_node()};
  int i, q, r = c.fd < 0 ? -errno : prepare(&c, 640, 480, codecs[0]);

  for (q = 0; !r && q < 2; q++)
    r = start_queue(&c, q);
  for (i = 0; !r && i < n; i++) {
    r = pump(&c, 1 + i % 7, stop);
    /* Pictures under way are lost with either queue: stop with none */
    for (q = 0; !r && q < 2; q++)
      if (which & 1 << q)
        r = stream(&c, q, 0);
    for (q = 0; !r && q < 2; q++)
      if (which & 1 << q)
        r = start_queue(&c, q);
  }
  if (!r)
    r = pump(&c, 10, 1);
  close_node(&c);
  return r;
}

static int case_both(void) { return rounds(50, 3, 0); }
static int case_reset(void) { return rounds(5, 2, 0); }
static int case_output(void) { return rounds(5, 1, 0); }
static int case_drain(void) { return rounds(5, 2, 1); }

/* On after a drain with V4L2_ENC_CMD_START, at once and by a slow client */
static int case_start(void) {
  struct client c = {.fd = open_node()};
  int n, q, r = c.fd < 0 ? -errno : prepare(&c, 640, 480, codecs[0]);

  for (q = 0; !r && q < 2; q++)
    r = start_queue(&c, q);
  for (n = 0; !r && n < 20; n++) {
    r = pump(&c, 1 + n % 7, 1);
    rest(n % 4 * 5);
    /* The last buffer before the command or behind it */
    if (!r && n % 2)
      r = queue(&c, 1, last_index, 0, 0, -1);
    if (!r)
      r = command(&c, V4L2_ENC_CMD_START);
    if (!r && !(n % 2))
      r = queue(&c, 1, last_index, 0, 0, -1);
  }
  if (!r)
    r = pump(&c, 10, 1);
  close_node(&c);
  return r;
}

/*
 * A second process with the same open file sets controls, or ends and begins
 * drains, while this one starts, encodes and stops. Pictures can be missing
 * then: only the session has to live.
 */
static int disturbed(int commands) {
  struct client c = {.fd = open_node()};
  int i, n, q, status, r = c.fd < 0 ? -errno : prepare(&c, 640, 480, codecs[0]);
  uint64_t seed = rng;
  pid_t pid;

  if (r) {
    close_node(&c);
    return r;
  }
  pid = fork();
  if (!pid) {
    alarm(60);
    chan = 1;
    rng = seed ^ 0x5bd1e995;
    for (;;) {
      if (commands)
        command(&c, rnd(2) ? V4L2_ENC_CMD_STOP : V4L2_ENC_CMD_START);
      else
        random_control(&c);
      if (dry)
        _exit(0);
      usleep(rnd(3000));
    }
  }
  for (n = 0; !r && n < 40; n++) {
    int which = 1 + n % 3;

    for (q = 0; !r && q < 2; q++)
      if (!n || which & 1 << q)
        r = start_queue(&c, q);
    for (i = 0; !r && (!n || which & 1) && i < c.count[0]; i++)
      r = queue(&c, 0, i, c.size[0], 0, -1);
    rest(rnd(30));
    which = 1 + (n + 1) % 3;
    for (q = 0; !r && q < 2; q++)
      if (which & 1 << q)
        r = stream(&c, q, 0);
  }
  if (pid > 0) {
    kill(pid, SIGKILL);
    waitpid(pid, &status, 0);
  }
  for (q = 0; !r && q < 2; q++)
    r = stream(&c, q, 0);
  for (q = 0; !r && q < 2; q++)
    r = start_queue(&c, q);
  if (!r && commands)
    command(&c, V4L2_ENC_CMD_START);
  /* A control can have made the encoder skip pictures */
  if (!r && commands)
    r = pump(&c, 10, 1);
  close_node(&c);
  return r;
}

static int case_controls(void) { return disturbed(0); }
static int case_commands(void) { return disturbed(1); }

/* The API's reset with pictures under way, whose stream is lost */
static int case_reset_busy(void) {
  struct client c = {.fd = open_node()};
  int i, n, q, r = c.fd < 0 ? -errno : prepare(&c, 1280, 720, codecs[0]);

  for (q = 0; !r && q < 2; q++)
    r = start_queue(&c, q);
  for (n = 0; !r && n < 5; n++) {
    for (i = 0; !r && i < c.count[0]; i++)
      r = queue(&c, 0, i, c.size[0], 0, -1);
    if (!r)
      r = stream(&c, 1, 0);
    if (!r)
      r = start_queue(&c, 1);
    rest(100);
    if (!r)
      r = stream(&c, 0, 0);
    if (!r)
      r = stream(&c, 1, 0);
    for (q = 0; !r && q < 2; q++)
      r = start_queue(&c, q);
  }
  if (!r)
    r = pump(&c, 10, 1);
  close_node(&c);
  return r;
}

/* Pictures queued on the raw queue that runs, before CAPTURE is started */
static int case_raw_first(void) {
  int i, n, r = 0;

  for (n = 0; !r && n < 4; n++) {
    struct client c = {.fd = open_node()};

    r = c.fd < 0 ? -errno : prepare(&c, 640, 480, codecs[n % ncodec]);
    if (!r)
      r = start_queue(&c, 0);
    for (i = 0; !r && i < c.count[0]; i++)
      r = queue(&c, 0, i, c.size[0], 0, -1);
    rest(50);
    if (!r)
      r = start_queue(&c, 1);
    rest(200);
    if (!r && dequeue(&c, 1, NULL, NULL) < 0 && !dry)
      r = -EIO;
    if (!r)
      r = stream(&c, 1, 0);
    if (!r)
      r = stream(&c, 0, 0);
    for (i = 0; !r && i < 2; i++)
      r = start_queue(&c, i);
    if (!r)
      r = pump(&c, 10, 1);
    close_node(&c);
  }
  return r;
}

/* Other sizes on the open node; another codec works or is refused */
static int case_sizes(void) {
  static const uint32_t size[][2] = {
      {320, 240}, {1920, 1080}, {640, 480}, {1280, 720}};
  struct client c = {.fd = open_node()};
  int q, r = c.fd < 0 ? -errno : 0;
  size_t i;

  for (i = 0; !r && i < 2 * ARRAY(size); i++) {
    uint32_t codec = codecs[i >= ARRAY(size) && ncodec > 1];
    const uint32_t *s = size[i % ARRAY(size)];

    r = prepare(&c, s[0], s[1], codec);
    for (q = 0; !r && q < 2; q++)
      r = start_queue(&c, q);
    if (!r)
      r = pump(&c, 5, 1);
    for (q = 0; !r && q < 2; q++) {
      r = stream(&c, q, 0);
      if (!r)
        r = request(&c, q, 0, V4L2_MEMORY_MMAP);
    }
  }
  if (r == -EBUSY && i > ARRAY(size))
    r = 0;
  close_node(&c);
  return r;
}

static int run_cases(void) {
  static const struct {
    const char *name;
    int (*run)(void);
  } all[] = {
      {"50 stops and starts of both queues", case_both},
      {"5 resets (CAPTURE only)", case_reset},
      {"5 resets with pictures under way", case_reset_busy},
      {"5 stops of OUTPUT only", case_output},
      {"5 drains, each with a reset", case_drain},
      {"20 drains, each with a START", case_start},
      {"pictures before CAPTURE is started", case_raw_first},
      {"other sizes and codecs on the open node", case_sizes},
      {"controls while a queue starts and stops", case_controls},
      {"commands while a queue starts and stops", case_commands},
  };
  int bad = 0, r;
  size_t i;

  for (i = 0; i < ARRAY(all); i++) {
    note("case: %s", all[i].name);
    r = all[i].run();
    if (!r)
      r = encode(640, 480, codecs[0], 10, 0);
    if (r)
      note("case FAILED: %s: %s", all[i].name, strerror(-r));
    printf("case %s: %s\n", all[i].name, r ? strerror(-r) : "passed");
    fflush(stdout);
    bad |= r;
    rest(300);
  }
  return bad != 0;
}

static uint32_t pick_size(int height) {
  static const uint32_t good[] = {128, 176, 240,  320,  480,  640,
                                  720, 800, 1080, 1088, 1280, 1920};
  static const uint32_t bad[] = {
      0,    1,     2,     15,    127,   129,   4096,  4097,       8192,
      8193, 16384, 23170, 32768, 46341, 65535, 65536, 0x7fffffff, 0xffffffff};
  uint32_t max = height ? 1088 : 1920, v;

  if (level == HOSTILE && !rnd(3))
    return bad[rnd(ARRAY(bad))];
  if (level >= ODD && !rnd(3))
    return 100 + rnd(max - 100); /* odd numbers, too */
  do
    v = good[rnd(ARRAY(good))];
  while (v > max);
  return v;
}

static uint32_t pick_codec(void) {
  if (level == HOSTILE && !rnd(8))
    return rnd(0x7fffffff);
  return codecs[rnd(ncodec)];
}

/* A buffer of another, small format: too small for most pictures */
static int foreign_dmabuf(void) {
  struct client o = {.fd = -1};
  struct v4l2_exportbuffer e = {.type = OUT_Q, .flags = O_RDWR};
  int fd = -1;

  o.fd = open_node();
  if (o.fd < 0)
    return -1;
  if (!set_format(&o, 0, 128 << rnd(4), 128 << rnd(3), V4L2_PIX_FMT_NV12) &&
      !request(&o, 0, 1, V4L2_MEMORY_MMAP)) {
    note("EXPBUF");
    if (!call(o.fd, VIDIOC_EXPBUF, &e) && !dry)
      fd = e.fd;
  }
  close_node(&o); /* the buffer lives on */
  return fd;
}

/* Noise as the picture, which a compressed format is read through */
static void scribble(struct client *c, int index) {
  struct v4l2_plane plane = {0};
  struct v4l2_buffer b = {.type = OUT_Q,
                          .index = index,
                          .memory = V4L2_MEMORY_MMAP,
                          .length = 1,
                          .m.planes = &plane};
  uint32_t i, *p;

  if (dry || c->memory[0] != V4L2_MEMORY_MMAP ||
      ioctl(c->fd, VIDIOC_QUERYBUF, &b))
    return;
  p = mmap(NULL, plane.length, PROT_READ | PROT_WRITE, MAP_SHARED, c->fd,
           plane.m.mem_offset);
  if (p == MAP_FAILED)
    return;
  note("noise in out %d", index);
  for (i = 0; i < plane.length / 4; i++)
    p[i] = rnd(0) ^ (uint32_t)(rng >> 32);
  munmap(p, plane.length);
}

/* One call with whatever state the client is in */
static void random_call(struct client *c) {
  int q = rnd(2), r, fd;
  uint32_t offset = 0, used;

  if (c->fd < 0) {
    memset(c, 0, sizeof(*c));
    c->fd = open_node();
    /* Most clients begin with something sensible, or nothing else is reached */
    if (c->fd >= 0 && rnd(4)) {
      set_format(c, 0, pick_size(0), pick_size(1), V4L2_PIX_FMT_NV12);
      if (rnd(4)) {
        for (q = 0; q < 2; q++)
          request(c, q, 4, V4L2_MEMORY_MMAP);
        for (r = 0; r < c->count[1]; r++)
          queue(c, 1, r, 0, 0, -1);
        stream(c, 0, 1);
        stream(c, 1, 1);
      }
    }
    return;
  }
  switch (rnd(40)) {
  case 0:
    close_node(c);
    break;
  case 1:
  case 2:
    set_format(c, 0, pick_size(0), pick_size(1),
               rnd(4) ? V4L2_PIX_FMT_NV12 : V4L2_PIX_FMT_QC08C);
    break;
  case 3:
  case 4:
    set_format(c, 1, pick_size(0), pick_size(1), pick_codec());
    break;
  case 5:
    select_crop(c, pick_size(0), pick_size(1));
    break;
  case 6:
    set_rate(c, q, rnd(3), level == HOSTILE ? rnd(0x7fffffff) : rnd(241));
    break;
  case 7:
  case 8:
  case 9:
    random_control(c);
    break;
  case 10:
    request(c, q, rnd(NBUF), rnd(4) ? V4L2_MEMORY_MMAP : V4L2_MEMORY_DMABUF);
    break;
  case 11:
    create(c, q, 1 + rnd(3), level == HOSTILE && rnd(2) ? rnd(1 << 20) : 0);
    break;
  case 12:
  case 13:
  case 14:
    stream(c, q, 1);
    break;
  case 15:
  case 16:
    stream(c, q, 0);
    break;
  case 17:
    command(c, rnd(3) ? V4L2_ENC_CMD_STOP : V4L2_ENC_CMD_START);
    break;
  case 18:
    rest(rnd(1000));
    break;
  case 19:
  case 20:
  case 21:
  case 22:
    rest(rnd(40));
    break;
  case 23:
  case 24:
    while (dequeue(c, q, NULL, NULL) >= 0)
      ;
    break;
  default:
    if (!c->count[q])
      break;
    fd = -1;
    used = c->size[q];
    if (level == HOSTILE && c->memory[q] == V4L2_MEMORY_DMABUF)
      fd = foreign_dmabuf();
    if (level == HOSTILE && !rnd(4))
      used = rnd(2) ? 1 : rnd(c->size[q] + 1);
    if (level == HOSTILE && !rnd(4))
      offset = rnd(2) ? rnd(c->size[q] + 1) : (used ? used - 1 : 0);
    r = rnd(c->count[q]);
    if (level == HOSTILE && !q && !rnd(4))
      scribble(c, r);
    queue(c, q, r, used, offset, fd);
    if (fd >= 0)
      close(fd);
  }
}

static void random_client(uint64_t seed, int calls) {
  struct client c = {.fd = -1};

  rng = seed | 1;
  while (calls-- > 0)
    random_call(&c);
  close_node(&c);
}

static int healthy(void) {
  int try;

  note("check");
  for (try = 0; try < 5; try++) {
    if (!encode(640, 480, codecs[0], 10, 0))
      return 1;
    rest(1000);
  }
  return 0;
}

static int probe(void) {
  struct v4l2_queryctrl q = {.id = V4L2_CTRL_FLAG_NEXT_CTRL};
  struct v4l2_fmtdesc d = {.type = CAP_Q};
  int fd;

  if (dry) {
    codecs[ncodec++] = V4L2_PIX_FMT_H264;
    codecs[ncodec++] = V4L2_PIX_FMT_HEVC;
    return 0;
  }
  fd = open(node, O_RDWR | O_NONBLOCK);
  if (fd < 0)
    return perror(node), -1;
  for (; ncodec < ARRAY(codecs) && !ioctl(fd, VIDIOC_ENUM_FMT, &d); d.index++)
    codecs[ncodec++] = d.pixelformat;
  for (; nctrl < NCTRL && !ioctl(fd, VIDIOC_QUERYCTRL, &q);
       q.id |= V4L2_CTRL_FLAG_NEXT_CTRL)
    if (!(q.flags & (V4L2_CTRL_FLAG_DISABLED | V4L2_CTRL_FLAG_READ_ONLY)) &&
        q.type != V4L2_CTRL_TYPE_CTRL_CLASS &&
        strstr((const char *)q.name, only))
      ctrls[nctrl++] = q;
  close(fd);
  return ncodec ? 0 : (fprintf(stderr, "not an encoder\n"), -1);
}

int main(int argc, char **argv) {
  static const char *const names[] = {"valid", "controls", "layers",
                                      "cases", "odd",      "hostile"};
  int opt, n = 0, bad = 0;
  double end;
  uint64_t seed;

  while ((opt = getopt(argc, argv, "nd:o:")) != -1) {
    if (opt == 'n')
      dry = 1;
    else if (opt == 'd')
      node = optarg;
    else if (opt == 'o')
      only = optarg;
    else
      return 2;
  }
  argv += optind;
  if (argc - optind != 4)
    return fprintf(
               stderr,
               "usage: encoder-stress [-n] [-d NODE] [-o WORD] "
               "valid|controls|layers|cases|odd|hostile SEED SECONDS LOG\n"),
           2;
  while (level <= HOSTILE && strcmp(argv[0], names[level]))
    level++;
  if (level > HOSTILE)
    return fprintf(stderr, "no level %s\n", argv[0]), 2;
  seed = strtoull(argv[1], NULL, 0);
  if (!dry && !node && find_node("qcom-iris-encoder"))
    return fprintf(stderr, "no iris encoder node\n"), 2;
  logfd = open(argv[3], O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
  if (logfd < 0)
    return perror(argv[3]), 2;
  if (probe())
    return 2;
  signal(SIGPIPE, SIG_IGN);

  note("level %s seed %llu", names[level], (unsigned long long)seed);
  if (level == CASES)
    return run_cases();
  end = now() + atoi(argv[2]);
  for (; now() < end && !bad && (!dry || n < 20); n++) {
    /* Each round has a seed of its own: one round can be made again alone */
    rng = (seed + n) * 0x9e3779b97f4a7c15ull | 1;
    rnd(1);
    note("round %d: seed %llu", n, (unsigned long long)seed + n);
    if (level <= LAYERS) {
      uint32_t w = pick_size(0), h = pick_size(1), codec = pick_codec();

      bad = encode(w, h, codec, 5 + rnd(60), 1) != 0;
    } else {
      random_clients(random_client);
      bad = !healthy();
    }
    rest(300);
  }
  note("%s after %d rounds", bad ? "FAILED" : "done", n);
  printf("%s seed %llu: %d rounds, %s\n", names[level],
         (unsigned long long)seed, n, bad ? "FAILED" : "passed");
  return bad;
}
