/* SPDX-License-Identifier: MIT */
/*
 * decoder-stress [-nb] [-d NODE] [-m | -c DIR] [-o WORD] LEVEL SEED SECONDS
 * LOG: calls to a stateful V4L2 decoder.
 *
 *   valid    what players do: sizes that change in the stream, seeks, another
 *            codec on the same open node, a drain and a new start. All
 *            pictures have to come back
 *   cases    the ways around the size and codec checks, one after the other,
 *            once (SECONDS does not count); -o WORD: only those with it in
 *            the name
 *   opens    200 times open, a few pictures, close (SECONDS does not count)
 *   careless the calls in any order, with real streams of the codec that is
 *            set in the buffers; clients that close or are killed at any
 *            moment, several at once
 *   foreign  the same, but the streams may be of another codec: the firmware
 *            itself stops at some of them, whatever the driver does
 *   streams  each stream of DIR played in several ways, once: through, with
 *            seeks, again after the end, a drain or a gap in the middle. Each
 *            picture is compared with a software decoder's. A call that fails
 *            or a decoder that hangs is a failure, and so is "DIFFERENT":
 *            pictures lost or wrong that a client may expect, or wrong ones
 *            after a drain. "note": others. -o WORD: the lines with it. -b:
 *            only what a kernel without patches 0216-0251 is known to live
 *            through; pictures are only reported then
 *
 * The streams: -c DIR has *.h264 and *.hevc (Annex B with access unit
 * delimiters) and *.ivf (VP9), named CODEC-WIDTHxHEIGHT.EXTENSION, up to
 * 1920x1088. For "streams" there is a CODEC-WIDTHxHEIGHT.EXTENSION.ref next to
 * it, with a line for each picture in the order of the stream: its place on the
 * screen (-1: not shown), the CRC-32 of it in NV12, and 1 if a decoder can
 * start there (scripts/lib/make-streams.py). -m makes "streams" for the model
 * of the firmware instead (kernel/tests/iris).
 *
 * The same SEED makes the same calls. LOG has each call before it is made. -d
 * NODE: not the one named qcom-iris-decoder. -n: no calls, only the log. Ends
 * with 0: fine, 1: something failed, 2: it could not run.
 */
#include "stress.h"

#include <dirent.h>

#define NCLIP 32
#define NFRAME 512
#define NCAP 32
#define NOUT 4
#define STAMPS 1024

enum level { VALID, CASES, OPENS, CARELESS, FOREIGN, STREAMS };

struct clip {
  char name[16];
  uint32_t codec, w, h;
  int nframe;
  int has_crc;
  struct {
    const uint8_t *data;
    uint32_t len;
    int key;
    int shown; /* its place on the screen, -1: none */
    int start; /* a decoder can start here */
    uint32_t crc;
  } frame[NFRAME];
};

static enum level level;
static int model, basic;
static const char *only = "";
static struct clip *clips[NCLIP];
static int nclip;

/* --- streams --- */

static struct clip *new_clip(uint32_t codec, uint32_t w, uint32_t h) {
  struct clip *c = nclip < NCLIP ? calloc(1, sizeof(*c)) : NULL;

  if (!c)
    exit(2);
  c->codec = codec;
  c->w = w;
  c->h = h;
  return clips[nclip++] = c;
}

static void add_frame(struct clip *c, const uint8_t *data, uint32_t len,
                      int key) {
  if (!len || c->nframe == NFRAME)
    return;
  c->frame[c->nframe].data = data;
  c->frame[c->nframe].len = len;
  c->frame[c->nframe].shown = c->nframe;
  c->frame[c->nframe].start = key;
  c->frame[c->nframe++].key = key;
}

/* struct model_frame of kernel/tests/iris/model.h */
static void model_clips(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_H264, V4L2_PIX_FMT_HEVC,
                                   V4L2_PIX_FMT_VP9};
  static const uint32_t size[][2] = {
      {320, 240}, {640, 360}, {854, 480}, {720, 1280}, {1920, 1080}};
  /* Behind the structure: SEI and slice of an H.264 picture, or a slice of HEVC
   */
  enum { KEY, INTER, RECOVERY, LEADING, KINDS };
  static const uint8_t h264[KINDS][11] = {
      {0, 0, 1, 0x65, 0xb0},
      {0, 0, 1, 0x41, 0xc0},
      {0, 0, 1, 6, 6, 1, 0x80, 0, 0, 1, 0x41},
      {0, 0, 1, 0x01, 0xa0},
  };
  static const uint8_t hevc[KINDS] = {19 << 1, 1 << 1, 21 << 1, 9 << 1};
  static const uint32_t magic[KINDS] = {0x32304453, 0x32304457, 0x32304458,
                                        0x32304459};
  size_t i, j;
  int k;

  for (i = 0; i < ARRAY(codec); i++)
    for (j = 0; j < ARRAY(size); j++) {
      struct clip *c = new_clip(codec[i], size[j][0], size[j][1]);
      uint8_t *data = calloc(KINDS, 1000);

      if (!data)
        exit(2);
      /* The first byte tells the kind in VP9, a NAL unit in the others */
      for (k = 0; k < KINDS; k++) {
        uint32_t f[] = {magic[k], codec[i], size[j][0], size[j][1]};
        uint8_t slice[] = {0, 0, 1, hevc[k]};

        memcpy(data + 1000 * k, f, sizeof(f));
        if (codec[i] == V4L2_PIX_FMT_HEVC)
          memcpy(data + 1000 * k + 32, slice, sizeof(slice));
        else
          memcpy(data + 1000 * k + 32, h264[k], sizeof(h264[k]));
        if (k == RECOVERY)
          data[1000 * k + 32 + sizeof(h264[k])] = 0xb0;
      }
      strcpy(c->name, "model");
      for (k = 0; k < 45; k++)
        add_frame(c, data + 1000 * (k % 15 ? INTER : KEY), 1000, !(k % 15));
      if (size[j][0] != 640)
        continue;
      if (codec[i] == V4L2_PIX_FMT_VP9) {
        /* New sizes, and no key picture there */
        uint32_t f[] = {magic[INTER], codec[i], 320, 240};
        uint8_t *small = calloc(1, 1000);

        if (!small)
          exit(2);
        memcpy(small, f, sizeof(f));
        c = new_clip(codec[i], size[j][0], size[j][1]);
        strcpy(c->name, "resize");
        for (k = 0; k < 40; k++)
          add_frame(c, k / 10 % 2 ? small : data + 1000 * (k ? INTER : KEY),
                    1000, !k);
        continue;
      }
      /* Recovery points instead of key pictures, with two pictures behind them
       * that are shown before and need those of the group before */
      c = new_clip(codec[i], size[j][0], size[j][1]);
      strcpy(c->name, "opengop");
      for (k = 0; k < 45; k++) {
        int n = k % 15, leading = k > 15 && (n == 1 || n == 2);

        add_frame(c,
                  data + 1000 * (!k        ? KEY
                                 : !n      ? RECOVERY
                                 : leading ? LEADING
                                           : INTER),
                  1000, !n);
        c->frame[k].key = !k;
        if (k >= 15)
          c->frame[k].shown = leading ? k - 1 : k + 2 * !n;
      }
    }
}

static void split_annexb(struct clip *c, const uint8_t *d, size_t len) {
  int hevc = c->codec == V4L2_PIX_FMT_HEVC, key = 0, type;
  size_t i, start = 0;

  for (i = 0; i + 4 < len; i++) {
    if (d[i] || d[i + 1] || d[i + 2] != 1)
      continue;
    type = hevc ? d[i + 3] >> 1 & 63 : d[i + 3] & 31;
    if (type == (hevc ? 35 : 9)) { /* a delimiter: the next picture */
      size_t at = i && !d[i - 1] ? i - 1 : i;

      add_frame(c, d + start, at - start, key);
      start = at;
      key = 0;
    }
    if (hevc ? type >= 16 && type <= 21 : type == 5)
      key = 1;
    i += 2;
  }
  add_frame(c, d + start, len - start, key);
}

static void split_ivf(struct clip *c, const uint8_t *d, size_t len) {
  size_t at = 32;
  uint32_t n;

  while (at + 12 < len) {
    memcpy(&n, d + at, 4);
    at += 12;
    if (n > len - at)
      break;
    /* Profile 0: marker, 2 bits of profile, show_existing, frame_type */
    add_frame(c, d + at, n, !(d[at] & 0x0c));
    at += n;
  }
}

static int load_ref(struct clip *c, const char *stream) {
  char path[600];
  unsigned int crc;
  int shown, start, n = 0;
  FILE *f;

  snprintf(path, sizeof(path), "%s.ref", stream);
  f = fopen(path, "r");
  if (!f)
    return perror(path), -1;
  while (n < c->nframe && fscanf(f, "%d %x %d", &shown, &crc, &start) == 3) {
    c->frame[n].shown = shown;
    c->frame[n].crc = crc;
    c->frame[n++].start = start;
  }
  fclose(f);
  c->has_crc = 1;
  return n == c->nframe
             ? 0
             : (fprintf(stderr, "%s: %d of %d\n", path, n, c->nframe), -1);
}

static int load_clips(const char *dir) {
  struct dirent *e;
  DIR *d = opendir(dir);

  if (!d)
    return perror(dir), -1;
  while ((e = readdir(d))) {
    char name[16], ext[8], path[512];
    unsigned int w, h;
    struct clip *c;
    uint8_t *data;
    int end = 0;
    long len;
    FILE *f;

    if (sscanf(e->d_name, "%15[a-z0-9]-%ux%u.%7[a-z0-9]%n", name, &w, &h, ext,
               &end) != 4 ||
        e->d_name[end])
      continue;
    snprintf(path, sizeof(path), "%s/%s", dir, e->d_name);
    f = fopen(path, "rb");
    if (!f || fseek(f, 0, SEEK_END) || (len = ftell(f)) <= 0)
      return perror(path), -1;
    rewind(f);
    data = malloc(len);
    if (!data || fread(data, 1, len, f) != (size_t)len)
      return perror(path), -1;
    fclose(f);
    c = new_clip(!strcmp(ext, "h264")   ? V4L2_PIX_FMT_H264
                 : !strcmp(ext, "hevc") ? V4L2_PIX_FMT_HEVC
                                        : V4L2_PIX_FMT_VP9,
                 w, h);
    strcpy(c->name, name);
    if (!strcmp(ext, "ivf"))
      split_ivf(c, data, len);
    else
      split_annexb(c, data, len);
    if (level == STREAMS && load_ref(c, path))
      return -1;
    if (!c->nframe || (level != STREAMS && !c->frame[0].key))
      return fprintf(stderr, "%s: no pictures\n", path), -1;
  }
  closedir(d);
  return nclip ? 0 : (fprintf(stderr, "%s: no streams\n", dir), -1);
}

static const struct clip *find_clip(uint32_t codec, int big) {
  const struct clip *c = NULL;
  int i;

  for (i = 0; i < nclip; i++)
    if ((!codec || clips[i]->codec == codec) &&
        (!c || (big ? clips[i]->w * clips[i]->h > c->w * c->h
                    : clips[i]->w * clips[i]->h < c->w * c->h)))
      c = clips[i];
  if (!c) {
    fprintf(stderr, "no stream in %.4s\n", (char *)&codec);
    exit(2);
  }
  return c;
}

static const struct clip *any_clip(uint32_t codec) {
  const struct clip *c;

  do
    c = clips[rnd(nclip)];
  while (codec && c->codec != codec);
  return c;
}

/* The stream of another codec in its place: the size, or the first one */
static const struct clip *same_size(const struct clip *like, uint32_t codec) {
  int i;

  for (i = 0; i < nclip; i++)
    if (clips[i]->codec == codec && clips[i]->w == like->w &&
        clips[i]->h == like->h)
      return clips[i];
  return find_clip(codec, 0);
}

/* --- a player --- */

/* What came out for the pictures of a stream */
struct tally {
  const struct clip *clip; /* NULL: nothing is checked */
  uint8_t seen[NFRAME], bad[NFRAME];
  uint32_t since; /* time stamps up to here belong to what was before */
  int unknown, twice, order, last;
};

struct player {
  struct client c;
  struct tally t;
  struct {
    uint32_t stamp;
    int frame;
  } sent_as[STAMPS]; /* the pictures by the number in their time stamp */
  void *cap[NCAP];
  uint32_t caplen, stride, lines, w, h;
  int ncap;
  int freed; /* the capture buffer that came with the last flag */
  void *map[NCAP];
  uint32_t maplen;
  int nmap;
  int unused[NCAP], nunused;
  int capture; /* its queue runs */
  int changed; /* a source change that waits for the last old picture */
  int sent, got, sought;
  uint32_t codec; /* of the last OUTPUT format that was accepted */
};

static int decoder_command(struct client *c, uint32_t cmd) {
  struct v4l2_decoder_cmd d = {.cmd = cmd};

  note("DECODER_CMD %u", cmd);
  return call(c->fd, VIDIOC_DECODER_CMD, &d);
}

static void subscribe(struct client *c) {
  struct v4l2_event_subscription s = {.type = V4L2_EVENT_SOURCE_CHANGE};

  call(c->fd, VIDIOC_SUBSCRIBE_EVENT, &s);
}

static int source_changed(struct client *c) {
  struct v4l2_event e;
  int seen = 0;

  while (!dry && !ioctl(c->fd, VIDIOC_DQEVENT, &e))
    seen |= e.type == V4L2_EVENT_SOURCE_CHANGE;
  if (seen)
    note("source change");
  return seen;
}

static void unmap(struct player *p) {
  while (p->nmap)
    munmap(p->map[--p->nmap], p->maplen);
}

static int map_output(struct player *p) {
  int i;

  unmap(p);
  p->maplen = p->c.len[0];
  for (i = 0; !dry && i < p->c.count[0] && i < NCAP; i++) {
    struct v4l2_plane plane = {0};
    struct v4l2_buffer b = {.type = OUT_Q,
                            .memory = V4L2_MEMORY_MMAP,
                            .index = i,
                            .length = 1,
                            .m.planes = &plane};

    if (ioctl(p->c.fd, VIDIOC_QUERYBUF, &b))
      return -errno;
    if (plane.length < p->maplen)
      p->maplen = plane.length;
    p->map[i] = mmap(NULL, plane.length, PROT_READ | PROT_WRITE, MAP_SHARED,
                     p->c.fd, plane.m.mem_offset);
    if (p->map[i] == MAP_FAILED)
      return -errno;
    p->nmap++;
  }
  return 0;
}

static void all_unused(struct player *p) {
  for (p->nunused = 0; p->nunused < p->c.count[0] && p->nunused < NCAP;)
    p->unused[p->nunused] = p->nunused, p->nunused++;
}

static int is_queued(struct client *c, int index) {
  struct v4l2_plane plane = {0};
  struct v4l2_buffer b = {.type = OUT_Q,
                          .memory = V4L2_MEMORY_MMAP,
                          .index = index,
                          .length = 1,
                          .m.planes = &plane};

  return !ioctl(c->fd, VIDIOC_QUERYBUF, &b) &&
         b.flags & (V4L2_BUF_FLAG_QUEUED | V4L2_BUF_FLAG_DONE);
}

static int queue_frame(struct player *p, int index, const struct clip *clip,
                       int n) {
  uint32_t len = clip->frame[n].len, stamp = queued_stamp + 1;

  p->sent_as[stamp % STAMPS].stamp = stamp;
  p->sent_as[stamp % STAMPS].frame = n;

  if (len > p->maplen)
    len = p->maplen;
  /* What the driver has stays as it is: other bytes are for "foreign" */
  if (!dry && index < p->nmap && !is_queued(&p->c, index))
    memcpy(p->map[index], clip->frame[n].data, len);
  return queue(&p->c, 0, index, len, 0, -1);
}

static int start_output(struct player *p, uint32_t codec, uint32_t w,
                        uint32_t h) {
  int r = set_format(&p->c, 0, w, h, codec);

  if (!r)
    p->codec = codec;
  if (!r)
    r = request(&p->c, 0, NOUT, V4L2_MEMORY_MMAP);
  if (!r)
    r = map_output(p);
  all_unused(p);
  return r ? r : stream(&p->c, 0, 1);
}

static int get_size(struct client *c, uint32_t *w, uint32_t *h) {
  struct v4l2_format f = {.type = CAP_Q};

  if (dry)
    return 0;
  if (ioctl(c->fd, VIDIOC_G_FMT, &f))
    return -errno;
  c->size[1] = f.fmt.pix_mp.plane_fmt[0].sizeimage;
  if (w) {
    *w = f.fmt.pix_mp.width;
    *h = f.fmt.pix_mp.height;
  }
  return 0;
}

static int queue_capture(struct client *c) {
  int i, r = 0;

  for (i = 0; !r && i < c->count[1]; i++)
    r = queue(c, 1, i, 0, 0, -1);
  return r;
}

/* --- the pictures against those of a software decoder --- */

static uint32_t crc32(uint32_t crc, const uint8_t *data, uint32_t len) {
  static uint32_t table[256];
  uint32_t i, k;

  for (i = 0; !table[1] && i < 256; i++) {
    table[255 - i] = 255 - i;
    for (k = 0; k < 8; k++)
      table[255 - i] =
          table[255 - i] >> 1 ^ (table[255 - i] & 1 ? 0xedb88320 : 0);
  }
  crc = ~crc;
  while (len--)
    crc = table[(crc ^ *data++) & 255] ^ crc >> 8;
  return ~crc;
}

static void unmap_capture(struct player *p) {
  while (p->ncap)
    munmap(p->cap[--p->ncap], p->caplen);
}

/* The buffers, and what of them is the picture */
static int map_capture(struct player *p) {
  struct v4l2_selection s = {.type = V4L2_BUF_TYPE_VIDEO_CAPTURE,
                             .target = V4L2_SEL_TGT_COMPOSE};
  struct v4l2_format f = {.type = CAP_Q};
  int i;

  unmap_capture(p);
  if (ioctl(p->c.fd, VIDIOC_G_FMT, &f) ||
      ioctl(p->c.fd, VIDIOC_G_SELECTION, &s))
    return -errno;
  if (f.fmt.pix_mp.pixelformat != V4L2_PIX_FMT_NV12)
    return -EINVAL;
  p->stride = f.fmt.pix_mp.plane_fmt[0].bytesperline;
  p->lines = f.fmt.pix_mp.height;
  p->w = s.r.width;
  p->h = s.r.height;
  p->caplen = p->c.len[1];
  if (p->stride < p->w || p->lines < p->h ||
      p->caplen < p->stride * (p->lines + (p->h + 1) / 2))
    return -EINVAL;
  for (i = 0; i < p->c.count[1] && i < NCAP; i++) {
    struct v4l2_plane plane = {0};
    struct v4l2_buffer b = {.type = CAP_Q,
                            .memory = V4L2_MEMORY_MMAP,
                            .index = i,
                            .length = 1,
                            .m.planes = &plane};

    if (ioctl(p->c.fd, VIDIOC_QUERYBUF, &b))
      return -errno;
    p->cap[i] = mmap(NULL, p->caplen, PROT_READ, MAP_SHARED, p->c.fd,
                     plane.m.mem_offset);
    if (p->cap[i] == MAP_FAILED)
      return -errno;
    p->ncap++;
  }
  return 0;
}

static void check_picture(struct player *p, int index, uint32_t flags) {
  uint32_t slot = dequeued_stamp % STAMPS, crc = 0, row;
  const struct clip *clip = p->t.clip;
  struct tally *t = &p->t;
  int n;

  if (!clip || dequeued_stamp <= t->since)
    return;
  n = p->sent_as[slot].frame;
  if (p->sent_as[slot].stamp != dequeued_stamp || n >= clip->nframe) {
    t->unknown++;
    return;
  }
  t->twice += t->seen[n];
  t->seen[n] = 1;
  t->order += clip->frame[n].shown < t->last;
  t->last = clip->frame[n].shown;
  t->bad[n] = !!(flags & V4L2_BUF_FLAG_ERROR);
  if (model && index < p->ncap) /* MODEL_WRONG of model.h */
    t->bad[n] |= *(uint32_t *)p->cap[index] == 0xbad0bad0;
  if (!clip->has_crc)
    return;
  for (row = 0; index < p->ncap && row < p->h + (p->h + 1) / 2; row++) {
    static uint8_t
        line[8192]; /* the buffer is not cached: read once, in one go */
    uint32_t len = row < p->h ? p->w : (p->w + 1) / 2 * 2;

    len = len < sizeof(line) ? len : sizeof(line);
    memcpy(line,
           (uint8_t *)p->cap[index] +
               p->stride * (row < p->h ? row : p->lines + row - p->h),
           len);
    crc = crc32(crc, line, len);
  }
  if (crc != clip->frame[n].crc)
    t->bad[n] = 1;
}

/* New capture buffers for the size that the decoder reports */
static int start_capture(struct player *p, int with_create) {
  struct v4l2_control v = {.id = V4L2_CID_MIN_BUFFERS_FOR_CAPTURE, .value = 4};
  struct client *c = &p->c;
  int r = 0;

  if (p->capture)
    r = stream(c, 1, 0);
  p->capture = 0;
  unmap_capture(p);
  if (!r && c->count[1])
    r = request(c, 1, 0, V4L2_MEMORY_MMAP);
  if (!r)
    r = get_size(c, NULL, NULL);
  if (!dry)
    ioctl(c->fd, VIDIOC_G_CTRL, &v);
  if (!r)
    r = with_create ? create(c, 1, v.value + 2, 0)
                    : request(c, 1, v.value + 2, V4L2_MEMORY_MMAP);
  if (!r && !dry && p->t.clip && (model || p->t.clip->has_crc))
    r = map_capture(p);
  if (!r)
    r = queue_capture(c);
  if (!r)
    r = stream(c, 1, 1);
  p->capture = !r;
  p->changed = 0;
  return r;
}

/*
 * Feed "frames" pictures of the clip from picture "from" on and take what
 * comes. With "stop": to the end of a drain; otherwise until all is fed. 0:
 * fine
 */
static int feed(struct player *p, const struct clip *clip, int from, int frames,
                int stop) {
  int r = 0, i, n = 0, stopped = 0, last = 0;
  double since = now();
  uint32_t used, flags;

  p->freed = -1;
  if (frames > clip->nframe - from)
    frames = clip->nframe - from;
  while (!r && (n < frames || (stop && !last))) {
    struct pollfd f = {.fd = p->c.fd, .events = POLLIN | POLLOUT | POLLPRI};
    int moved = 0;

    while (!r && n < frames && p->nunused) {
      r = queue_frame(p, p->unused[--p->nunused], clip, from + n++);
      p->sent++;
      moved = 1;
    }
    if (!r && stop && n == frames && !stopped) {
      r = decoder_command(&p->c, V4L2_DEC_CMD_STOP);
      stopped = 1;
    }
    if (r || dry)
      break;
    poll(&f, 1, 100);
    if (source_changed(&p->c)) {
      p->changed = 1;
      moved = 1;
    }
    if (p->changed && !p->capture)
      r = start_capture(p, 0);
    while (!r && p->nunused < NCAP &&
           (i = dequeue(&p->c, 0, NULL, NULL)) >= 0) {
      p->unused[p->nunused++] = i;
      moved = 1;
    }
    while (!r && p->capture) {
      used = flags = 0;
      i = dequeue(&p->c, 1, &used, &flags);
      if (i < 0 && i != -EPIPE)
        break;
      moved = 1;
      p->got += used > 0;
      if (i >= 0 && used)
        check_picture(p, i, flags);
      if (i == -EPIPE || flags & V4L2_BUF_FLAG_LAST) {
        /* The event comes before the last old picture */
        if (source_changed(&p->c))
          p->changed = 1;
        if (p->changed) {
          r = start_capture(p, 0);
          continue;
        }
        last = 1;
        p->freed = i;
        break;
      }
      r = queue(&p->c, 1, i, 0, 0, -1);
    }
    if (last && !stopped)
      r = -EPIPE;
    if (moved)
      since = now();
    else
      usleep(1000); /* poll() says POLLERR at once in some states */
    if (now() - since > 8)
      r = -ETIMEDOUT;
  }
  if (r)
    note("fed %d of %d, got %d: %s", n, frames, p->got, strerror(-r));
  return r;
}

static int open_player(struct player *p) {
  memset(p, 0, sizeof(*p));
  p->c.fd = open_node();
  if (p->c.fd < 0)
    return -errno;
  p->codec = V4L2_PIX_FMT_H264; /* what the driver begins with */
  subscribe(&p->c);
  return 0;
}

static void close_player(struct player *p) {
  close_node(&p->c); /* with the buffers mapped still: allowed */
  unmap(p);
  unmap_capture(p);
}

/* All pictures there? Not to be told after a seek */
static int complete(struct player *p) {
  if (dry || (p->sought ? p->got > 0 : p->got == p->sent))
    return 0;
  note("sent %d pictures, got %d", p->sent, p->got);
  return -EIO;
}

/*
 * A stop of OUTPUT ends a change of size that is under way: its last buffer
 * says nothing about the new pictures any more. CAPTURE has to stop with it
 * then. A client that does it later, at that buffer, gets -EBUSY until the
 * decoder has reported the size again (docs/hardware/video.md).
 */
static int seek(struct player *p, int both) {
  int r;

  if (source_changed(&p->c))
    p->changed = 1;
  both |= p->changed;
  r = stream(&p->c, 0, 0);
  if (!r && both && p->capture) {
    r = stream(&p->c, 1, 0);
    if (!r)
      r = queue_capture(&p->c);
    if (!r)
      r = stream(&p->c, 1, 1);
  }
  all_unused(p);
  p->changed = 0;
  p->sought = 1;
  return r ? r : stream(&p->c, 0, 1);
}

/* After a drain: all closed but the node */
static int stop_player(struct player *p, int buffers) {
  int r = stream(&p->c, 0, 0);

  if (!r)
    r = stream(&p->c, 1, 0);
  p->capture = p->changed = p->sent = p->got = p->sought = 0;
  unmap(p);
  unmap_capture(p);
  if (!r && buffers)
    r = request(&p->c, 0, 0, V4L2_MEMORY_MMAP);
  if (!r && buffers)
    r = request(&p->c, 1, 0, V4L2_MEMORY_MMAP);
  return r;
}

static int key_frame(const struct clip *c) {
  int n = rnd(c->nframe);

  while (!c->frame[n].key)
    n--;
  return n;
}

/* One plain decode from open to close */
static int decode(const struct clip *clip, int frames) {
  struct player p;
  int r = open_player(&p);

  if (r)
    return r;
  r = start_output(&p, clip->codec, clip->w, clip->h);
  if (!r)
    r = feed(&p, clip, 0, frames, 1);
  if (!r)
    r = complete(&p);
  close_player(&p);
  return r;
}

/* What a player does: a few files on one open node */
static int play(void) {
  int files = 1 + rnd(3), parts, seeks, r;
  const struct clip *clip = any_clip(0);
  struct player p;

  r = open_player(&p);
  while (!r && files--) {
    /* Room for each stream of the codec, as the pictures may get larger */
    const struct clip *big = find_clip(clip->codec, 1);

    r = start_output(&p, clip->codec, big->w, big->h);
    parts = 1 + rnd(4);
    seeks = rnd(2) ? 0 : rnd(6);
    while (!r && parts-- > 1) {
      r = feed(&p, clip, 0, 5 + rnd(40), 0);
      if (rnd(2))
        clip = any_clip(clip->codec);
      while (!r && seeks && !rnd(2)) {
        seeks--;
        r = seek(&p, rnd(2));
        if (!r)
          r = feed(&p, clip, key_frame(clip), 1 + rnd(20), 0);
      }
    }
    if (!r)
      r = feed(&p, clip, 0, 10 + rnd(40), 1);
    if (!r)
      r = complete(&p);
    if (!r && !rnd(3)) { /* a drain in the middle: START goes on */
      r = decoder_command(&p.c, V4L2_DEC_CMD_START);
      if (!r)
        r = seek(&p, 1);
      if (!r)
        r = feed(&p, clip, 0, 20, 1);
    }
    if (!r && files) {
      clip = any_clip(0);
      r = stop_player(&p, 1);
    }
  }
  close_player(&p);
  return r;
}

/* --- cases --- */

/* Another codec on the open node, with and without an end of the old stream */
static int case_codec(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_H264, V4L2_PIX_FMT_HEVC,
                                   V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264};
  struct player p;
  size_t i;
  int r = open_player(&p);

  for (i = 0; !r && i < 2 * ARRAY(codec); i++) {
    const struct clip *clip = find_clip(codec[i % ARRAY(codec)], i & 1);

    r = start_output(&p, clip->codec, clip->w, clip->h);
    if (!r)
      r = feed(&p, clip, 0, 20, i < ARRAY(codec));
    if (!r && i < ARRAY(codec))
      r = complete(&p);
    if (!r)
      r = stop_player(&p, 1);
  }
  close_player(&p);
  return r;
}

/* The codec set several times, also with buffers of the first one, never used
 */
static int case_undecided(void) {
  const struct clip *a = find_clip(V4L2_PIX_FMT_VP9, 1),
                    *b = find_clip(V4L2_PIX_FMT_H264, 0);
  struct player p;
  int r = open_player(&p);

  if (!r)
    r = set_format(&p.c, 0, a->w, a->h, a->codec);
  if (!r)
    r = request(&p.c, 0, 4, V4L2_MEMORY_MMAP);
  if (!r)
    r = request(&p.c, 0, 0, V4L2_MEMORY_MMAP);
  if (!r)
    r = start_output(&p, b->codec, b->w, b->h);
  if (!r)
    r = feed(&p, b, 0, 20, 1);
  if (!r)
    r = complete(&p);
  close_player(&p);
  return r;
}

/* START after the stream has grown, without new capture buffers */
static int case_start_grown(void) {
  const struct clip *small = find_clip(V4L2_PIX_FMT_H264, 0),
                    *big = find_clip(V4L2_PIX_FMT_H264, 1);
  int r, i, tries, last = 0;
  uint32_t used = 0, flags = 0;
  struct player p;

  r = open_player(&p);
  if (!r)
    r = start_output(&p, small->codec, big->w, big->h);
  if (!r)
    r = feed(&p, small, 0, 10, 0);
  for (i = 0; !r && i < 3 && p.nunused; i++)
    r = queue_frame(&p, p.unused[--p.nunused], big, i);
  for (tries = 0; !r && !dry && !last && tries < 300; tries++) {
    while (p.capture && (i = dequeue(&p.c, 1, &used, &flags)) >= 0 && !last) {
      last = flags & V4L2_BUF_FLAG_LAST;
      if (!last)
        queue(&p.c, 1, i, 0, 0, -1);
    }
    while (p.nunused < NCAP && (i = dequeue(&p.c, 0, NULL, NULL)) >= 0)
      r = queue_frame(&p, i, big, 0);
    if (!p.capture && source_changed(&p.c))
      r = start_capture(&p, 0);
    rest(10);
  }
  if (!r && !dry && !last)
    r = -ETIMEDOUT;
  if (!r) {
    /* Refused or not: nothing may be written over the small buffers */
    decoder_command(&p.c, V4L2_DEC_CMD_START);
    queue_capture(&p.c);
    rest(300);
    r = start_capture(&p, 0);
  }
  if (!r)
    r = seek(&p, 1);
  if (!r)
    r = feed(&p, big, 0, 20, 1);
  close_player(&p);
  return r;
}

/* A smaller OUTPUT format between two starts, the small buffers for it */
static int case_shrunk(void) {
  const struct clip *small = find_clip(V4L2_PIX_FMT_H264, 0),
                    *big = find_clip(V4L2_PIX_FMT_H264, 1);
  struct player p;
  int r = open_player(&p), i;

  if (!r)
    r = start_output(&p, big->codec, big->w, big->h);
  if (!r)
    r = feed(&p, big, 0, 20, 1);
  if (!r)
    r = stop_player(&p, 1);
  if (!r)
    r = set_format(&p.c, 0, small->w, small->h, big->codec);
  if (!r)
    r = request(&p.c, 0, NOUT, V4L2_MEMORY_MMAP);
  if (!r)
    r = map_output(&p);
  all_unused(&p);
  /* Capture first, with buffers for the small size: later it is refused */
  if (!r)
    r = request(&p.c, 1, 6, V4L2_MEMORY_MMAP);
  if (!r)
    r = queue_capture(&p.c);
  if (!r)
    r = stream(&p.c, 1, 1);
  p.capture = !r;
  if (!r)
    r = stream(&p.c, 0, 1);
  /* The old size again: does the decoder say so? */
  for (i = 0; !r && i < 3; i++)
    r = queue_frame(&p, p.unused[--p.nunused], big, i);
  rest(300);
  if (!r)
    r = seek(&p, 1);
  if (!r)
    r = feed(&p, big, 0, 20, 1);
  close_player(&p);
  return r;
}

/* The same with the capture queue alone, OUTPUT goes on */
static int case_capture_shrunk(void) {
  const struct clip *big = find_clip(V4L2_PIX_FMT_HEVC, 1);
  struct player p;
  int r = open_player(&p);

  if (!r)
    r = start_output(&p, big->codec, big->w, big->h);
  if (!r)
    r = feed(&p, big, 0, 10, 0);
  if (!r)
    r = stream(&p.c, 1, 0);
  p.capture = 0;
  if (!r)
    r = request(&p.c, 1, 0, V4L2_MEMORY_MMAP);
  if (!r) {
    set_format(&p.c, 1, 320, 240, V4L2_PIX_FMT_NV12);
    if (create(&p.c, 1, 6, 200000) >= 0) { /* a size of the client's own */
      queue_capture(&p.c);
      stream(&p.c, 1, 1);
      rest(200);
      stream(&p.c, 1, 0);
    }
    r = start_capture(&p, 0);
  }
  if (!r)
    r = seek(&p, 1);
  if (!r)
    r = feed(&p, big, 0, 20, 1);
  close_player(&p);
  return r;
}

/*
 * CAPTURE stopped in the middle of the stream and started again, OUTPUT goes on
 * and gets pictures in between
 */
static int case_capture_again(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_H264, V4L2_PIX_FMT_HEVC,
                                   V4L2_PIX_FMT_VP9};
  int i, k, r = 0;

  for (i = 0; !r && i < 24; i++) {
    const struct clip *clip = find_clip(codec[i % 3], i & 1);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    if (!r)
      r = feed(&p, clip, 0, 10, i % 8 == 7);
    if (!r)
      r = stream(&p.c, 1, 0);
    p.capture = 0;
    if (!r && i & 2)
      r = request(&p.c, 1, 0, V4L2_MEMORY_MMAP);
    for (k = 0; !r && k < p.nunused; k++)
      r = queue_frame(&p, p.unused[k], clip, k);
    p.nunused = 0;
    if (!r && i % 5 == 4)
      r = decoder_command(&p.c, V4L2_DEC_CMD_STOP);
    rest(i & 4 ? 30 : 0);
    if (!r)
      r = start_capture(&p, 0);
    if (!r && i % 5 != 4)
      r = feed(&p, clip, key_frame(clip), 20, 1);
    close_player(&p);
  }
  return r;
}

/* The same at once after the pictures were queued, while the hardware works */
static int case_capture_busy(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_HEVC};
  int i, k, n, r = 0;

  for (i = 0; !r && i < 8; i++) {
    const struct clip *clip = find_clip(codec[i % 4], 1);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    for (n = 0; !r && n < 8; n++) {
      r = feed(&p, clip, key_frame(clip), 3 + rnd(6), 0);
      rest(rnd(12));
      if (!r)
        r = stream(&p.c, 1, 0);
      p.capture = 0;
      if (!r && n & 1)
        r = request(&p.c, 1, 0, V4L2_MEMORY_MMAP);
      rest(rnd(3) ? 0 : 30);
      for (k = 0; !r && n & 2 && k < 2 && p.nunused; k++)
        r = queue_frame(&p, p.unused[--p.nunused], clip, k);
      if (!r)
        r = start_capture(&p, 0);
      rest(rnd(3) ? 0 : 60);
    }
    if (!r)
      r = seek(&p, 1);
    if (!r)
      r = feed(&p, clip, 0, 10, 1);
    close_player(&p);
  }
  return r;
}

/*
 * CAPTURE started with no buffer or a few, and stopped while decoded pictures
 * wait for more; and a buffer queued while a source change waits
 */
static int case_no_room(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_HEVC};
  int i, k, q, r = 0;

  for (i = 0; !r && i < 24; i++) {
    const struct clip *clip = any_clip(codec[i % 4]);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    if (!r && i & 8) { /* a change in the middle of the stream */
      r = feed(&p, clip, 0, 6, 0);
      clip = any_clip(clip->codec);
      rest(60);
      while (!r && !dry && p.nunused < NCAP &&
             (k = dequeue(&p.c, 0, NULL, NULL)) >= 0)
        p.unused[p.nunused++] = k;
    }
    for (k = 0; !r && k < NOUT && p.nunused; k++)
      r = queue_frame(&p, p.unused[--p.nunused], clip, k);
    rest(80);
    if (!r && source_changed(&p.c)) {
      if (p.capture)
        r = stream(&p.c, 1, 0);
      if (!r && p.c.count[1])
        r = request(&p.c, 1, 0, V4L2_MEMORY_MMAP);
      if (!r)
        r = request(&p.c, 1, 12, V4L2_MEMORY_MMAP);
      for (k = 0; !r && k < i / 8 % 3; k++)
        r = queue(&p.c, 1, k, 0, 0, -1);
      if (!r)
        r = stream(&p.c, 1, 1);
      p.capture = !r;
    }
    rest(rnd(80));
    q = !rnd(3);
    if (!r)
      r = stream(&p.c, q, 0);
    if (!r)
      r = stream(&p.c, !q, 0);
    p.capture = 0;
    all_unused(&p);
    if (!r)
      r = stream(&p.c, 0, 1);
    clip = any_clip(clip->codec);
    if (!r)
      r = feed(&p, clip, 0, 12, 0);
    /* Another size; buffers go back until the last one says so */
    if (!r)
      r = feed(&p, any_clip(clip->codec), 0, 12, 1);
    close_player(&p);
  }
  /* The same with a capture queue that ran before the first picture */
  for (i = 0; !r && i < 16; i++) {
    const struct clip *big = find_clip(codec[i % 4], 1), *clip;
    struct player p;

    do
      clip = any_clip(big->codec);
    while (clip == big);
    r = open_player(&p);
    if (!r)
      r = set_format(&p.c, 0, big->w, big->h, big->codec);
    if (!r)
      r = start_capture(&p, 0);
    if (!r)
      r = start_output(&p, big->codec, big->w, big->h);
    for (k = 0; !r && k < NOUT; k++)
      r = queue_frame(&p, k, clip, k);
    rest(40);
    if (!r)
      r = stream(&p.c, 1, 0);
    if (!r && i & 4)
      r = decoder_command(&p.c, V4L2_DEC_CMD_STOP);
    for (k = 0; !r && k < i / 5; k++)
      r = queue(&p.c, 1, k, 0, 0, -1);
    if (!r)
      r = stream(&p.c, 1, 1);
    rest(5 + rnd(80));
    if (!r && i & 1)
      r = stream(&p.c, 0, 0);
    close_player(&p);
  }
  return r;
}

/*
 * START after the stream has become smaller: the old capture buffers would do.
 * The driver may refuse it, then the capture queue has to be started again
 */
static int case_start_shrunk(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, k, r = 0;

  for (i = 0; !r && i < 12; i++) {
    const struct clip *big = find_clip(codec[i % 3], 1), *clip;
    struct player p;

    do
      clip = any_clip(big->codec);
    while (clip == big);
    r = open_player(&p);
    if (!r && i & 1) { /* large capture buffers before the first picture */
      r = set_format(&p.c, 0, big->w, big->h, big->codec);
      if (!r)
        r = start_capture(&p, 0);
    }
    if (!r)
      r = start_output(&p, big->codec, big->w, big->h);
    if (!r && !(i & 1))
      r = feed(&p, big, 0, 8, 0);
    if (!r && !(i & 1))
      r = seek(&p, 1);
    for (k = 0; !r && k < NOUT && p.nunused; k++)
      r = queue_frame(&p, p.unused[--p.nunused], clip, k);
    rest(60);
    if (!r && source_changed(&p.c) && decoder_command(&p.c, V4L2_DEC_CMD_START))
      r = start_capture(&p, 0);
    rest(rnd(12));
    if (!r)
      r = seek(&p, 1);
    if (!r)
      r = feed(&p, clip, 0, 10, 1);
    close_player(&p);
  }
  return r;
}

/*
 * A drain in the middle of the stream, which goes on after it with a picture
 * that needs older ones: what comes out of it does not matter, but that the
 * decoder lives and is right again at the next key picture
 */
static int case_goes_on(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, k, n, r = 0;

  for (i = 0; !r && i < 20; i++) {
    const struct clip *clip = any_clip(codec[i / 2 % 4 % 3]);
    int hasty = i & 1; /* does not wait for the end of the drain */
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    if (!r)
      r = feed(&p, clip, 0, 5 + rnd(30), !hasty);
    if (!r && hasty) {
      r = decoder_command(&p.c, V4L2_DEC_CMD_STOP);
      rest(rnd(5));
    }
    if (!r && !hasty && rnd(2))
      r = decoder_command(&p.c, V4L2_DEC_CMD_START);
    else if (!r)
      r = start_capture(&p, 0);
    rest(rnd(2) ? 0 : 60);
    while (!r && !dry && p.nunused < NCAP &&
           (k = dequeue(&p.c, 0, NULL, NULL)) >= 0)
      p.unused[p.nunused++] = k;
    if (!r && rnd(2)) /* another size, too */
      clip = any_clip(clip->codec);
    for (k = 1 + rnd(12), n = k + 1 + rnd(3); !r && k < n && p.nunused; k++)
      r = queue_frame(&p, p.unused[--p.nunused], clip, k);
    rest(100);
    if (!r)
      r = seek(&p, 1);
    if (!r)
      r = feed(&p, clip, 0, 10, 1);
    close_player(&p);
  }
  return r;
}

/* A drain of nothing may have no end. START without it ends the session */
static int drain_ended(struct player *p) {
  uint32_t flags;
  int i, k, r = 0;

  for (k = 0; !dry && !r && k < 20; k++) {
    flags = 0;
    i = dequeue(&p->c, 1, NULL, &flags);
    r = i == -EPIPE || (i >= 0 && flags & V4L2_BUF_FLAG_LAST);
    if (i < 0)
      rest(10);
  }
  return r;
}

/*
 * CAPTURE is started again in the middle, or both queues are, and the stream
 * drained at once, without a new picture. Then pictures that need older ones:
 * the decoder has forgotten all of them
 */
static int case_empty_drain(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_H264, V4L2_PIX_FMT_HEVC,
                                   V4L2_PIX_FMT_VP9};
  int i, k, n, r = 0;

  for (i = 0; !r && i < 18; i++) {
    const struct clip *clip = any_clip(codec[i % 3]);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    if (!r)
      r = feed(&p, clip, 0, 5 + rnd(20), 0);
    if (!r)
      r = i / 3 & 1 ? seek(&p, 1) : start_capture(&p, 0);
    if (!r)
      r = decoder_command(&p.c, V4L2_DEC_CMD_STOP);
    rest(30);
    if (!r && !(i / 3 & 1))
      r = start_capture(&p, 0);
    else if (!r && drain_ended(&p))
      r = decoder_command(&p.c, V4L2_DEC_CMD_START);
    while (!r && !dry && p.nunused < NCAP &&
           (k = dequeue(&p.c, 0, NULL, NULL)) >= 0)
      p.unused[p.nunused++] = k;
    for (k = 1 + rnd(12), n = k + 3; !r && k < n && p.nunused; k++)
      r = queue_frame(&p, p.unused[--p.nunused], clip, k);
    rest(100);
    if (!r)
      r = seek(&p, 1);
    if (!r)
      r = feed(&p, clip, 0, 10, 1);
    close_player(&p);
  }
  return r;
}

/*
 * Many short drains: capture buffers come back to the driver while the
 * firmware flushes at the end of each
 */
static int case_drains(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, k, r = 0;

  for (i = 0; !r && i < 6; i++) {
    const struct clip *clip = find_clip(codec[i % 3], 0);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    for (k = 0; !r && k < 60; k++) {
      r = feed(&p, clip, 0, 6 + rnd(8), 1);
      if (!r)
        r = seek(&p, 1);
    }
    close_player(&p);
  }
  return r;
}

/*
 * CAPTURE first, in the size of the stream: no change to report. Some stop
 * OUTPUT again after a few pictures, or queue more capture buffers at once
 */
static int case_capture_first(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_H264, V4L2_PIX_FMT_HEVC,
                                   V4L2_PIX_FMT_VP9};
  int i, k, r = 0;

  for (i = 0; !r && i < 24; i++) {
    const struct clip *clip = find_clip(codec[i % 3], i & 1);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = set_format(&p.c, 0, clip->w, clip->h, clip->codec);
    if (!r)
      r = request(&p.c, 0, NOUT, V4L2_MEMORY_MMAP);
    if (!r)
      r = map_output(&p);
    all_unused(&p);
    if (!r)
      r = request(&p.c, 1, i & 2 ? 4 : 12, V4L2_MEMORY_MMAP);
    if (!r && i & 4)
      r = queue(&p.c, 1, 0, 0, 0, -1);
    if (!r && !(i & 4))
      r = queue_capture(&p.c);
    if (!r)
      r = stream(&p.c, 1, 1);
    p.capture = !r;
    for (k = 1; !r && i & 4 && k < p.c.count[1]; k++)
      r = queue(&p.c, 1, k, 0, 0, -1);
    if (!r)
      r = stream(&p.c, 0, 1);
    if (!r && i & 8) {
      for (k = 0; !r && p.nunused; k++)
        r = queue_frame(&p, p.unused[--p.nunused], clip, k);
      rest(i & 16 ? 300 : 0);
      if (!r)
        r = seek(&p, i % 5 == 0);
    }
    if (!r)
      r = feed(&p, clip, 0, 30, 1);
    /*
     * If the report of the format crossed a stop of OUTPUT alone, the last
     * buffer on CAPTURE belongs to the old stream, and CAPTURE cannot be
     * started before the next report (SERIES.md). A seek has to help
     */
    if (i & 8 && i % 5 && (r == -EPIPE || r == -EBUSY)) {
      r = seek(&p, 1);
      if (!r)
        r = feed(&p, clip, 0, 30, 1);
    }
    if (!r)
      r = complete(&p);
    close_player(&p);
  }
  return r;
}

/* CREATE_BUFS as the first call that makes buffers */
static int case_create(void) {
  const struct clip *clip = find_clip(V4L2_PIX_FMT_H264, 0);
  struct player p;
  int r = open_player(&p);

  if (!r)
    r = set_format(&p.c, 0, clip->w, clip->h, clip->codec);
  if (!r)
    r = create(&p.c, 0, NOUT, 0);
  if (!r)
    r = map_output(&p);
  all_unused(&p);
  if (!r)
    r = stream(&p.c, 0, 1);
  if (!r)
    r = feed(&p, clip, 0, 20, 1);
  if (!r)
    r = complete(&p);
  close_player(&p);
  return r;
}

static int case_seeks(void) {
  const struct clip *clip = NULL;
  struct player p;
  int i, r = open_player(&p);

  clip = find_clip(V4L2_PIX_FMT_VP9, 0);
  if (!r)
    r = start_output(&p, clip->codec, 1920, 1088);
  for (i = 0; !r && i < 50; i++) {
    r = feed(&p, any_clip(clip->codec), 0, 1 + rnd(8), 0);
    if (!r)
      r = seek(&p, i & 1);
  }
  if (!r)
    r = feed(&p, clip, 0, 20, 1);
  close_player(&p);
  return r;
}

/* The node closed after each number of calls */
static int case_close(void) {
  const struct clip *clip = find_clip(V4L2_PIX_FMT_H264, 0),
                    *big = find_clip(V4L2_PIX_FMT_H264, 1);
  struct player p;
  int i, r = 0;

  for (i = 0; !r && i < 24; i++) {
    r = open_player(&p);
    if (!r && i > 0)
      r = set_format(&p.c, 0, big->w, big->h, clip->codec);
    if (!r && i > 1)
      r = start_output(&p, clip->codec, big->w, big->h);
    if (!r && i > 2)
      r = queue_frame(&p, p.unused[--p.nunused], clip, 0);
    if (!r && i > 3)
      r = feed(&p, clip, 1, i, 0);
    if (!r && i > 14)
      r = feed(&p, big, 0, i & 3, 0);
    if (!r && i > 18)
      r = decoder_command(&p.c, V4L2_DEC_CMD_STOP);
    if (!r && i > 21)
      r = stream(&p.c, i & 1, 0);
    close_player(&p);
  }
  return r;
}

/* The codec changes from a second process while the first one starts */
static int case_race(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_H264, V4L2_PIX_FMT_VP9};
  struct player p;
  int i, status, r = open_player(&p);
  pid_t pid;

  if (r)
    return r;
  pid = fork();
  if (!pid) {
    alarm(60);
    for (i = 0; i < 20000; i++) {
      struct v4l2_format f = {.type = OUT_Q};

      f.fmt.pix_mp.width = i & 4 ? 1920 : 320;
      f.fmt.pix_mp.height = i & 4 ? 1080 : 240;
      f.fmt.pix_mp.pixelformat = codec[i & 1];
      f.fmt.pix_mp.num_planes = 1;
      if (!dry)
        ioctl(p.c.fd, VIDIOC_S_FMT, &f);
    }
    _exit(0);
  }
  for (i = 0; i < 40; i++) {
    const struct clip *clip = find_clip(codec[rnd(2)], rnd(2));

    if (!start_output(&p, clip->codec, clip->w, clip->h))
      for (r = 0; r < 3 && p.nunused; r++)
        queue_frame(&p, p.unused[--p.nunused], clip, r);
    if (source_changed(&p.c))
      start_capture(&p, 0);
    rest(rnd(30));
    stop_player(&p, 1);
  }
  if (pid > 0) {
    kill(pid, SIGKILL);
    waitpid(pid, &status, 0);
  }
  close_player(&p);
  return 0;
}

static const struct clip *clip_of_width(uint32_t codec, uint32_t w) {
  int i;

  for (i = 0; i < nclip; i++)
    if (clips[i]->codec == codec && clips[i]->w == w)
      return clips[i];
  return find_clip(codec, 0);
}

/* All capture buffers that the driver does not have */
static void refill(struct player *p) {
  int i;

  while (dequeue(&p->c, 1, NULL, NULL) >= 0)
    ;
  for (i = 0; i < p->c.count[1]; i++)
    queue(&p->c, 1, i, 0, 0, -1); /* -EINVAL: it has it */
}

/*
 * After the end of a drain OUTPUT alone has been started again. The decoder may
 * report a format, also the old one, and then wants CAPTURE to be started
 * again; if it does not, START goes on. Plays "frames" pictures to the end of a
 * drain.
 */
static int play_after_drain(struct player *p, const struct clip *clip, int from,
                            int frames, int *changed) {
  int k, r = 0;

  *changed = 0;
  for (k = 0; !r && k < 3; k++)
    r = queue_frame(p, p->unused[--p->nunused], clip, from + k);
  for (k = 0; !r && !dry && !*changed && k < 50; k++) {
    rest(10);
    *changed = source_changed(&p->c);
  }
  if (!r)
    r = *changed ? start_capture(p, 0)
                 : decoder_command(&p->c, V4L2_DEC_CMD_START);
  if (!r && !*changed)
    refill(p); /* they came back at the stop */
  return r ? r : feed(p, clip, from + 3, frames - 3, 1);
}

/* OUTPUT alone started again after a drain: another size, then the same one */
static int case_drained_restart(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, bad = 0;

  for (i = 0; i < 6; i++) {
    const struct clip *clip = clip_of_width(codec[i % 3], 640),
                      *next = clip_of_width(codec[i % 3], i < 3 ? 320 : 640);
    int r, before, changed = 0;
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    if (!r)
      r = feed(&p, clip, 0, 10, 1);
    before = p.got;
    if (!r)
      r = stream(&p.c, 0, 0);
    all_unused(&p);
    if (!r)
      r = stream(&p.c, 0, 1);
    if (!r)
      r = play_after_drain(&p, next, 0, 10, &changed);
    if (!dry && (r || p.got - before != 10)) {
      note("round %d %.4s: event %d, result %d, %d of 10 pictures", i,
           (const char *)&next->codec, changed, r, p.got - before);
      bad = r ? r : -EIO;
    }
    close_player(&p);
  }
  return bad;
}

/* A seek of OUTPUT alone, right at a change of the size */
static int case_seek_at_change(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, k, bad = 0;

  for (i = 0; i < 45; i++) {
    const struct clip *clip = clip_of_width(codec[i % 3], 640),
                      *next = clip_of_width(codec[i % 3], 320);
    struct player p;
    int r;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    if (!r)
      r = feed(&p, clip, 0, 10, 0);
    for (k = 0; !r && k < 2 && p.nunused; k++)
      r = queue_frame(&p, p.unused[--p.nunused], next, k);
    usleep(dry ? 0 : rnd(i & 1 ? 1500 : 15000));
    if (!r)
      r = stream(&p.c, 0, 0);
    all_unused(&p);
    if (!r)
      r = stream(&p.c, 0, 1);
    if (!r)
      r = feed(&p, next, 0, 12, 1);
    /*
     * The stop dropped the event, but the last buffer before the change had
     * gone out already: a client can only start CAPTURE again
     */
    if (r == -EPIPE) {
      rest(50);
      source_changed(&p.c);
      r = start_capture(&p, 0);
      if (r == -EBUSY) /* before the new report */
        r = seek(&p, 1);
      if (!r)
        r = feed(&p, next, 0, 12, 1);
    }
    if (r) {
      note("round %d %.4s: %s", i, (const char *)&next->codec, strerror(-r));
      bad = r;
    }
    close_player(&p);
  }
  return bad;
}

/*
 * START in the same moment as the last buffer of a drain comes, with a capture
 * buffer queued right before it or after it: the firmware still flushes
 */
static int case_start_at_once(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, n, r = 0;

  for (i = 0; !r && i < 12; i++) {
    const struct clip *clip = any_clip(codec[i < 10 ? 0 : i - 9]);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    for (n = 0; !r && n < 100; n++) {
      int before = rnd(2);

      r = feed(&p, clip, 0, 1 + rnd(4), 1);
      if (!r && before && p.freed >= 0)
        r = queue(&p.c, 1, p.freed, 0, 0, -1);
      if (!r)
        r = decoder_command(&p.c, V4L2_DEC_CMD_START);
      if (!r && !before && p.freed >= 0)
        r = queue(&p.c, 1, p.freed, 0, 0, -1);
      if (!r)
        r = complete(&p);
    }
    close_player(&p);
  }
  return r;
}

/*
 * After each drain CAPTURE is started again instead: the other way to go on.
 * Known, with the driver before these patches, too: a single VP9 picture then
 * sometimes stays with the firmware (docs/hardware/video.md). Only that is let
 * pass, with a line that says so; all that comes after it has to work.
 */
static int case_capture_at_once(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, n, frames, stalls = 0, r = 0;

  for (i = 0; !r && i < 6; i++) {
    const struct clip *clip = any_clip(codec[i < 4 ? 0 : i - 3]);
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    for (n = 0; !r && n < 40; n++) {
      frames = 1 + rnd(4);
      r = feed(&p, clip, 0, frames, 1);
      if (r == -ETIMEDOUT && clip->codec == V4L2_PIX_FMT_VP9 && n &&
          frames == 1 && p.got == p.sent - 1) {
        note("known: the picture after drain %d stays away", n);
        stalls++;
        r = 0;
        break;
      }
      if (!r)
        r = start_capture(&p, 0);
      if (!r)
        r = complete(&p);
    }
    close_player(&p);
  }
  if (stalls)
    printf("known: a single VP9 picture after a drain and CAPTURE's restart "
           "stayed away in %d of 4 streams\n",
           stalls);
  return r;
}

/*
 * A key picture that the driver has let through, but that CAPTURE's
 * stop flushes before it is decoded; then pictures that need it. way 0: after
 * a drain and START, 1: at the start of the stream, 2: the drain without a
 * picture before it
 */
static int case_key_flushed(void) {
  static const uint32_t codec[] = {V4L2_PIX_FMT_VP9, V4L2_PIX_FMT_H264,
                                   V4L2_PIX_FMT_HEVC};
  int i, k, r = 0, bad = 0;

  for (i = 0; i < 9; i++) {
    const struct clip *clip = clip_of_width(codec[i % 3], 640);
    int way = i / 3;
    struct player p;

    r = open_player(&p);
    if (!r)
      r = start_output(&p, clip->codec, clip->w, clip->h);
    if (way != 1) {
      if (!r)
        r = feed(&p, clip, 0, 10, way == 0);
      if (!r && way == 2) {
        r = start_capture(&p, 0);
        if (!r)
          r = decoder_command(&p.c, V4L2_DEC_CMD_STOP);
        rest(50);
        if (!r && !drain_ended(&p))
          note("no end");
      }
      if (!r)
        r = decoder_command(&p.c, V4L2_DEC_CMD_START);
      rest(50);
      while (!r && !dry && p.nunused < NCAP &&
             (k = dequeue(&p.c, 0, NULL, NULL)) >= 0)
        p.unused[p.nunused++] = k;
      /* No capture buffer is with the driver: the key picture waits */
      if (!r)
        r = queue_frame(&p, p.unused[--p.nunused], clip, 0);
      rest(20);
    } else {
      if (!r)
        r = queue_frame(&p, p.unused[--p.nunused], clip, 0);
      for (k = 0; !r && !dry && k < 50 && !source_changed(&p.c); k++)
        rest(10);
      if (!r)
        r = get_size(&p.c, NULL, NULL);
      if (!r)
        r = request(&p.c, 1, 8, V4L2_MEMORY_MMAP);
      if (!r)
        r = stream(&p.c, 1, 1); /* no buffer yet */
      p.capture = !r;
      rest(20);
    }
    if (!r)
      r = start_capture(&p, 0);
    for (k = 1; !r && k < 3 && p.nunused; k++)
      r = queue_frame(&p, p.unused[--p.nunused], clip, k);
    rest(100);
    if (!r)
      r = seek(&p, 1);
    if (!r)
      r = feed(&p, clip, 0, 10, 1);
    printf("key flushed: way %d %.4s: %d\n", way, (const char *)&clip->codec,
           r);
    bad |= r;
    close_player(&p);
  }
  return bad;
}

static int run_cases(void) {
  static const struct {
    const char *name;
    int (*run)(void);
  } all[] = {
      {"another codec on the open node", case_codec},
      {"a codec that was never used", case_undecided},
      {"START after the stream has grown", case_start_grown},
      {"pictures without a buffer", case_no_room},
      {"START after the stream has shrunk", case_start_shrunk},
      {"a smaller format between two starts", case_shrunk},
      {"small capture buffers for a running stream", case_capture_shrunk},
      {"capture stopped and started in the middle", case_capture_again},
      {"capture stopped while the hardware works", case_capture_busy},
      {"a drain and on in the middle", case_goes_on},
      {"a drain without a picture before it", case_empty_drain},
      {"360 short drains", case_drains},
      {"capture first", case_capture_first},
      {"CREATE_BUFS alone", case_create},
      {"OUTPUT started again after a drain", case_drained_restart},
      {"OUTPUT started again at a change", case_seek_at_change},
      {"1200 drains with START at once", case_start_at_once},
      {"240 drains with CAPTURE again at once", case_capture_at_once},
      {"key picture flushed", case_key_flushed},
      {"50 seeks", case_seeks},
      {"close at any moment", case_close},
      {"the codec against a second process", case_race},
  };
  int bad = 0, r;
  size_t i;

  for (i = 0; i < ARRAY(all); i++) {
    if (!strstr(all[i].name, only))
      continue;
    note("case: %s", all[i].name);
    r = all[i].run();
    /* Each client after it has to work */
    if (!r)
      r = decode(find_clip(0, 0), 10);
    if (r)
      note("case FAILED: %s: %s", all[i].name, strerror(-r));
    printf("case %s: %s\n", all[i].name, r ? strerror(-r) : "passed");
    fflush(stdout);
    bad |= r;
    rest(300);
  }
  return bad != 0;
}

/* --- streams --- */

/* The first place from "n" on where a decoder can start */
static int next_start(const struct clip *c, int n) {
  while (n < c->nframe && !c->frame[n].start)
    n++;
  return n;
}

/* In the middle of a group; there may be only one */
static int in_a_group(const struct clip *c) {
  int n = next_start(c, 1);

  return (n < c->nframe ? n : c->nframe / 2) + 5;
}

/* Every picture from now on is one of this stream */
static void check_from_here(struct player *p, const struct clip *clip) {
  memset(&p->t, 0, sizeof(p->t));
  p->t.clip = clip;
  p->t.last = -1;
  p->t.since = queued_stamp;
}

static int begin(struct player *p, const struct clip *clip) {
  int r = open_player(p);

  check_from_here(p, clip);
  return r ? r : start_output(p, clip->codec, clip->w, clip->h);
}

/* What was sent from "from" to "to", with a start at "from": all there? */
struct result {
  int want, lost, bad, other, between;
};

static void judge(struct player *p, int from, int to, struct result *res) {
  const struct clip *c = p->t.clip;
  int n, first = -1;

  if (to > c->nframe)
    to = c->nframe;
  for (n = from; n < to; n++) {
    int shown = c->frame[n].shown;

    if (shown < 0)
      continue;
    if (first < 0)
      first = shown;
    if (shown < first) /* needs pictures from before the start */
      continue;
    res->want++;
    res->lost += !p->t.seen[n];
    res->bad += p->t.seen[n] && p->t.bad[n];
    p->t.seen[n] = 0;
  }
}

/* Pictures that may be lost, but not come out wrong */
static void judge_gap(struct player *p, int from, struct result *res) {
  int n;

  for (n = from; n < p->t.clip->nframe; n++) {
    res->bad += p->t.seen[n] && p->t.bad[n];
    res->between += p->t.seen[n] && !p->t.bad[n];
    p->t.seen[n] = 0;
  }
}

static void judge_rest(struct player *p, struct result *res) {
  int n;

  for (n = 0; n < p->t.clip->nframe; n++)
    res->other += p->t.seen[n];
  res->other += p->t.unknown + p->t.twice + p->t.order;
}

static int way_through(struct player *p, const struct clip *c,
                       struct result *res) {
  int r = feed(p, c, 0, c->nframe, 1);

  judge(p, next_start(c, 0), c->nframe, res);
  return r;
}

/* From the middle on, where a decoder cannot start */
static int way_cut(struct player *p, const struct clip *c, struct result *res) {
  int r, from = next_start(c, 1) + 7;

  if (next_start(c, from) >= c->nframe)
    return 0; /* nothing to come */
  r = feed(p, c, from, c->nframe, 1);
  judge(p, next_start(c, from), c->nframe, res);
  return r;
}

static int seeks(struct player *p, const struct clip *c, struct result *res,
                 int both) {
  int r, from = next_start(c, 1);

  r = feed(p, c, 0, 20, 0);
  for (; !r && from < c->nframe; from = next_start(c, from + 20)) {
    r = seek(p, both);
    if (r)
      break;
    judge_rest(p, res); /* nothing of before is asked for */
    check_from_here(p, c);
    /* No drain at the end: the next seek is in the middle again */
    r = feed(p, c, from, c->nframe, 1);
    judge(p, from, c->nframe, res);
    if (!r && next_start(c, from + 20) < c->nframe) {
      r = seek(p, 1);
      if (!r)
        r = feed(p, c, next_start(c, 0), 20, 0);
    }
  }
  return r;
}

static int way_seeks(struct player *p, const struct clip *c,
                     struct result *res) {
  return seeks(p, c, res, 1);
}

static int way_seeks_output(struct player *p, const struct clip *c,
                            struct result *res) {
  return seeks(p, c, res, 0);
}

static int start_again(const struct clip *c, int i) {
  int from = next_start(c, i == 1 ? c->nframe / 3 : 0);

  return from < c->nframe ? from : next_start(c, 0);
}

/* Again from the start, and from the middle, after the end */
static int way_loop(struct player *p, const struct clip *c,
                    struct result *res) {
  int i, r = way_through(p, c, res);

  for (i = 0; !r && i < 3; i++) {
    int from = start_again(c, i);

    r = seek(p, 1);
    check_from_here(p, c);
    if (!r)
      r = feed(p, c, from, c->nframe, 1);
    judge(p, from, c->nframe, res);
  }
  return r;
}

/* The same as V4L2 has it: OUTPUT alone is stopped and started */
static int way_loop_output(struct player *p, const struct clip *c,
                           struct result *res) {
  int i, changed, r = way_through(p, c, res);

  for (i = 0; !r && i < 3; i++) {
    int from = start_again(c, i);

    check_from_here(p, c);
    r = stream(&p->c, 0, 0);
    all_unused(p);
    if (!r)
      r = stream(&p->c, 0, 1);
    if (!r)
      r = play_after_drain(p, c, from, c->nframe - from, &changed);
    judge(p, from, c->nframe, res);
  }
  return r;
}

/*
 * A drain in the middle; what follows needs the pictures of before. The gen1
 * firmware forgets them with every drain: right are the pictures up to the
 * drain and those from the next place on where a decoder can start. What is
 * between them, or shown before that place, may be lost, but not wrong.
 */
static int drain_and_on(struct player *p, const struct clip *c,
                        struct result *res, int missing) {
  int at = in_a_group(c), r = feed(p, c, 0, at, 1);

  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_START);
  if (!r)
    refill(p);
  if (!r)
    r = feed(p, c, at + missing, c->nframe, 1);
  judge(p, 0, at, res);
  judge(p, next_start(c, at + missing), c->nframe, res);
  judge_gap(p, at, res);
  return r;
}

static int way_drain(struct player *p, const struct clip *c,
                     struct result *res) {
  return drain_and_on(p, c, res, 0);
}

static int way_drain_gap(struct player *p, const struct clip *c,
                         struct result *res) {
  return drain_and_on(p, c, res, 4);
}

/* Pictures are missing in the middle */
static int way_gap(struct player *p, const struct clip *c, struct result *res) {
  int at = in_a_group(c), r = feed(p, c, 0, at, 0);

  if (!r)
    r = feed(p, c, at + 4, c->nframe, 1);
  judge(p, next_start(c, at + 4), c->nframe, res);
  return r;
}

/*
 * CAPTURE is started again in the middle, the stream drained without a new
 * picture, CAPTURE started again; then on where a decoder can start
 */
static int way_empty_drain(struct player *p, const struct clip *c,
                           struct result *res) {
  int from = next_start(c, 20), r = feed(p, c, 0, 20, 0);

  if (!r)
    r = start_capture(p, 0);
  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_STOP);
  rest(30);
  if (!r)
    r = start_capture(p, 0);
  check_from_here(p, c);
  if (!r)
    r = feed(p, c, from, c->nframe, 1);
  judge(p, from, c->nframe, res);
  judge_gap(p, from, res);
  return r;
}

/* The same, but START goes on. With "from" in the middle of a group first */
static int empty_drain_start(struct player *p, const struct clip *c,
                             struct result *res, int from) {
  int i, r = feed(p, c, 0, 20, 0);

  if (!r)
    r = start_capture(p, 0);
  while (!r && p->nunused < NCAP && (i = dequeue(&p->c, 0, NULL, NULL)) >= 0)
    p->unused[p->nunused++] = i;
  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_STOP);
  if (!r && !drain_ended(p))
    r = -ETIMEDOUT;
  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_START);
  if (!r)
    refill(p);
  check_from_here(p, c);
  if (!r)
    r = feed(p, c, from, c->nframe, 1);
  judge(p, next_start(c, from), c->nframe, res);
  judge_gap(p, from, res);
  return r;
}

static int way_empty_start(struct player *p, const struct clip *c,
                           struct result *res) {
  return empty_drain_start(p, c, res, next_start(c, 20));
}

static int way_empty_start_middle(struct player *p, const struct clip *c,
                                  struct result *res) {
  return empty_drain_start(p, c, res, 20);
}

/* A drain in the middle, START, and another drain at once */
static int way_two_drains(struct player *p, const struct clip *c,
                          struct result *res) {
  int at = in_a_group(c), r = feed(p, c, 0, at, 1);

  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_START);
  if (!r)
    refill(p);
  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_STOP);
  if (!r && !drain_ended(p))
    r = -ETIMEDOUT;
  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_START);
  if (!r)
    refill(p);
  if (!r)
    r = feed(p, c, at, c->nframe, 1);
  judge(p, 0, at, res);
  judge(p, next_start(c, at), c->nframe, res);
  judge_gap(p, at, res);
  return r;
}

/* A drain before the first picture. CAPTURE runs already, in the right size */
static int way_drain_first(struct player *p, const struct clip *c,
                           struct result *res) {
  int r = stream(&p->c, 0, 0);

  if (!r)
    r = start_capture(p, 0);
  if (!r)
    r = stream(&p->c, 0, 1);
  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_STOP);
  if (!r && drain_ended(p)) {
    r = decoder_command(&p->c, V4L2_DEC_CMD_START);
    if (!r)
      refill(p);
  }
  if (!r)
    r = feed(p, c, 0, c->nframe, 1);
  judge(p, next_start(c, 0), c->nframe, res);
  return r;
}

/* CAPTURE alone is stopped and started in the middle, and the stream goes on */
static int way_capture_again(struct player *p, const struct clip *c,
                             struct result *res) {
  int at = in_a_group(c), r = feed(p, c, 0, at, 0);

  if (!r)
    r = start_capture(p, 0);
  if (!r)
    r = feed(p, c, at, c->nframe, 1);
  judge(p, next_start(c, at), c->nframe, res);
  judge_gap(p, at, res);
  return r;
}

/*
 * After a drain in the middle comes no place for long where a decoder can
 * start, as in a stream with an intra refresh. The pictures may be wrong, but
 * there have to be some again.
 */
static int way_no_start(struct player *p, const struct clip *c,
                        struct result *res) {
  int at = in_a_group(c), frames = next_start(c, at) - at, sent = 0, before;
  int r = feed(p, c, 0, at, 1);

  before = p->got;
  if (!r)
    r = decoder_command(&p->c, V4L2_DEC_CMD_START);
  if (!r)
    refill(p);
  check_from_here(p, c);
  for (; !r && sent < 330; sent += frames)
    r = feed(p, c, at, frames, sent + frames >= 330);
  res->want = 1;
  res->lost = p->got == before;
  return r;
}

/* The parameter sets of an H.264 stream in buffers of their own */
static struct clip *split_params(const struct clip *c) {
  static const uint8_t none[] = {0, 0, 0,    1,    0x67, 0x42, 0, 0,
                                 0, 1, 0x68, 0xce, 0,    0,    0, 0};
  struct clip *s = calloc(1, sizeof(*s));
  int n;

  if (!s)
    exit(2);
  *s = *c;
  s->nframe = 0;
  for (n = 0; n < c->nframe && s->nframe + 2 <= NFRAME; n++) {
    const uint8_t *d = c->frame[n].data;
    uint32_t at = 0, len = c->frame[n].len;

    if (c->frame[n].start) {
      while (at + 3 < len && !(!d[at] && !d[at + 1] && d[at + 2] == 1 &&
                               (d[at + 3] & 31) >= 1 && (d[at + 3] & 31) <= 5))
        at++;
      if (at && !d[at - 1] && !model)
        at--;
      s->frame[s->nframe].data = model ? none : d;
      s->frame[s->nframe].len = model ? sizeof(none) : at;
      s->frame[s->nframe].shown = -1;
      s->frame[s->nframe++].start = 1;
      if (model)
        at = 0;
    }
    s->frame[s->nframe] = c->frame[n];
    s->frame[s->nframe].data += at;
    s->frame[s->nframe].len -= at;
    s->frame[s->nframe++].start = 0;
  }
  return s;
}

/*
 * exact: a client may expect every picture. drain: some may be lost, but none
 * may be wrong. Otherwise what comes is reported,
 * and has to be read next to what the released kernel does.
 * basic: a kernel without patches 0216-0251 is known to live through it.
 */
static int run_streams(void) {
  static const struct {
    const char *name;
    int (*run)(struct player *p, const struct clip *c, struct result *res);
    uint32_t codec; /* 0: all */
    int exact, basic, split;
    int drain; /* pictures may be lost there, but never wrong */
  } way[] = {
      {"through", way_through, 0, 1, 1, 0, 0},
      {"seeks", way_seeks, 0, 1, 1, 0, 0},
      {"seeks, OUTPUT alone", way_seeks_output, 0, 1, 1, 0, 0},
      {"again after the end", way_loop, 0, 1, 1, 0, 0},
      {"again after the end, OUTPUT alone", way_loop_output, 0, 1, 0, 0, 0},
      {"a drain in the middle", way_drain, V4L2_PIX_FMT_H264, 1, 1, 0, 1},
      {"a drain in the middle", way_drain, V4L2_PIX_FMT_HEVC, 1, 1, 0, 1},
      {"a drain in the middle", way_drain, V4L2_PIX_FMT_VP9, 1, 0, 0, 1},
      {"pictures missing", way_gap, 0, 0, 1, 0, 0},
      {"pictures missing after a drain", way_drain_gap, 0, 1, 0, 0, 1},
      {"cut in the middle", way_cut, 0, 0, 1, 0, 0},
      {"a drain of nothing", way_empty_drain, 0, 1, 0, 0, 1},
      {"parameter sets apart", way_through, V4L2_PIX_FMT_H264, 1, 1, 1, 0},
      {"parameter sets apart, seeks", way_seeks, V4L2_PIX_FMT_H264, 1, 1, 1, 0},
      {"parameter sets apart, a drain of nothing", way_empty_drain,
       V4L2_PIX_FMT_H264, 1, 0, 1, 1},
      {"a drain of nothing, START", way_empty_start, 0, 1, 0, 0, 1},
      {"a drain of nothing, START in a group", way_empty_start_middle, 0, 1, 0,
       0, 1},
      {"two drains, the second of nothing", way_two_drains, 0, 1, 0, 0, 1},
      {"a drain before the first picture", way_drain_first, 0, 1, 0, 0, 0},
      {"CAPTURE again in the middle", way_capture_again, 0, 1, 0, 0, 1},
      {"no start for long after a drain", way_no_start, V4L2_PIX_FMT_H264, 1, 0,
       0, 0},
      {"no start for long after a drain", way_no_start, V4L2_PIX_FMT_HEVC, 1, 0,
       0, 0},
  };
  int i, r, bad = 0, different = 0;
  char line[96];
  size_t w;

  for (i = 0; i < nclip; i++) {
    const struct clip *whole = clips[i];
    /* These need not come out right: no start, or one that decoders differ in
     */
    int odd =
        !strcmp(whole->name, "refresh") || !strcmp(whole->name, "intraonly");

    if (model && whole->w != 640)
      continue;
    /* It crashed the firmware there in both tries: patch 0246 */
    if (basic && !strcmp(whole->name, "resize"))
      continue;
    for (w = 0; w < ARRAY(way); w++) {
      struct result res = {0};
      const struct clip *c = whole;
      static struct player p;
      const char *verdict;

      snprintf(line, sizeof(line), "%.4s %s: %s", (const char *)&c->codec,
               c->name, way[w].name);
      if ((way[w].codec && way[w].codec != c->codec) || !strstr(line, only) ||
          (basic && !way[w].basic))
        continue;
      if (way[w].split)
        c = split_params(whole);
      note("stream %s", line);
      r = begin(&p, c);
      if (!r)
        r = way[w].run(&p, c, &res);
      judge_rest(&p, &res);
      close_player(&p);
      if (way[w].split)
        free((void *)c);
      if (dry)
        continue;
      rest(100);
      if (!r && res.want && !res.lost && !res.bad)
        verdict = "right";
      else if (r)
        verdict = "FAILED";
      else
        verdict = way[w].drain && res.bad                         ? "DIFFERENT"
                  : way[w].exact && !odd && (res.want || res.bad) ? "DIFFERENT"
                                                                  : "note";
      different += !strcmp(verdict, "DIFFERENT");
      printf("stream %-9s %s: of %d pictures %d lost, %d wrong; %d others, %d "
             "between%s%s\n",
             verdict, line, res.want, res.lost, res.bad, res.other, res.between,
             r ? "; " : "", r ? strerror(-r) : "");
      fflush(stdout);
      bad |= !!r;
      if (r) /* the driver may have to start the firmware again */
        rest(3000);
    }
  }
  printf("streams: %s, %d DIFFERENT\n", bad ? "FAILED" : "no failure",
         different);
  return bad || (!basic && different);
}

/* --- careless --- */

static uint32_t any_size(int height) {
  static const uint32_t size[] = {0,   16,  127,  128,  240,  320,
                                  480, 640, 1088, 1280, 1920, 0xffffffff};

  return rnd(3) ? size[rnd(ARRAY(size))] : 16 + rnd(height ? 1088 : 1920);
}

static void random_call(struct player *p) {
  struct client *c = &p->c;
  const struct clip *clip;
  int q = rnd(2), i;

  if (c->fd < 0) {
    if (open_player(p) || !rnd(4))
      return;
    clip = any_clip(0);
    if (!start_output(p, clip->codec, clip->w, clip->h) && rnd(4))
      feed(p, clip, 0, 1 + rnd(30), 0);
    return;
  }
  switch (rnd(32)) {
  case 0:
    close_player(p);
    break;
  case 1:
  case 2:
    i = any_size(0);
    q = any_size(1);
    clip = any_clip(0);
    if (!set_format(c, 0, i, q, clip->codec))
      p->codec = clip->codec;
    break;
  case 3:
    set_format(c, 1, any_size(0), any_size(1),
               rnd(3) ? V4L2_PIX_FMT_NV12 : V4L2_PIX_FMT_QC08C);
    break;
  case 4:
  case 5:
    if (!q)
      unmap(p);
    request(c, q, rnd(NBUF), V4L2_MEMORY_MMAP);
    if (!q)
      map_output(p);
    break;
  case 6:
    create(c, q, 1 + rnd(3), rnd(2) ? 4096 + rnd(1 << 21) : 0);
    if (!q)
      map_output(p);
    break;
  case 7:
  case 8:
  case 9:
  case 10:
    stream(c, q, 1);
    break;
  case 11:
  case 12:
    stream(c, q, 0);
    break;
  case 13:
    decoder_command(c, V4L2_DEC_CMD_START);
    break;
  case 14:
    decoder_command(c, V4L2_DEC_CMD_STOP);
    break;
  case 15:
    source_changed(c);
    start_capture(p, rnd(2));
    break;
  case 16:
  case 17:
    all_unused(p);
    break;
  case 18:
  case 19:
    rest(rnd(60));
    break;
  case 20:
  case 21:
    while (dequeue(c, q, NULL, NULL) >= 0)
      ;
    break;
  case 22:
  case 23:
  case 24:
    if (c->count[1])
      queue(c, 1, rnd(c->count[1]), 0, 0, -1);
    break;
  default:
    clip = any_clip(0);
    if (level == CARELESS && p->codec)
      clip = same_size(clip, p->codec);
    for (i = 0; i < p->nmap; i++)
      queue_frame(p, i, clip, i % clip->nframe);
  }
}

static void random_client(uint64_t seed, int calls) {
  struct player p = {.c.fd = -1};

  rng = seed | 1;
  while (calls-- > 0)
    random_call(&p);
  close_player(&p);
}

static int healthy(void) {
  int try;

  note("check");
  for (try = 0; try < 5; try++) {
    if (!decode(find_clip(0, 0), 10))
      return 1;
    rest(1000);
  }
  return 0;
}

int main(int argc, char **argv) {
  static const char *const names[] = {"valid",    "cases",   "opens",
                                      "careless", "foreign", "streams"};
  const char *dir = NULL;
  int opt, n = 0, bad = 0;
  uint64_t seed;
  double end;

  while ((opt = getopt(argc, argv, "nbmd:c:o:")) != -1) {
    if (opt == 'n')
      dry = 1;
    else if (opt == 'b')
      basic = 1;
    else if (opt == 'm')
      model = 1;
    else if (opt == 'd')
      node = optarg;
    else if (opt == 'c')
      dir = optarg;
    else if (opt == 'o')
      only = optarg;
    else
      return 2;
  }
  argv += optind;
  if (argc - optind != 4 || model == !!dir)
    return fprintf(stderr,
                   "usage: decoder-stress [-nb] [-d NODE] -m | -c DIR "
                   "[-o WORD] valid|cases|opens|careless|foreign|streams "
                   "SEED SECONDS LOG\n"),
           2;
  while (level <= STREAMS && strcmp(argv[0], names[level]))
    level++;
  if (level > STREAMS)
    return fprintf(stderr, "no level %s\n", argv[0]), 2;
  if (model)
    model_clips();
  else if (load_clips(dir))
    return 2;
  seed = strtoull(argv[1], NULL, 0);
  if (!dry && !node && find_node("qcom-iris-decoder"))
    return fprintf(stderr, "no iris decoder node\n"), 2;
  logfd = open(argv[3], O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
  if (logfd < 0)
    return perror(argv[3]), 2;

  note("level %s seed %llu", names[level], (unsigned long long)seed);
  rng = seed * 0x9e3779b97f4a7c15ull | 1;
  if (level == CASES)
    return run_cases();
  if (level == STREAMS)
    return run_streams();
  end = now() + (level == OPENS ? 1000 : atoi(argv[2]));
  for (; now() < end && !bad && (!dry || n < 20) && (level != OPENS || n < 200);
       n++) {
    rng = (seed + n) * 0x9e3779b97f4a7c15ull | 1;
    rnd(1);
    note("round %d: seed %llu", n, (unsigned long long)seed + n);
    if (level == VALID) {
      bad = play() != 0;
    } else if (level == OPENS) {
      bad = decode(any_clip(0), 1 + rnd(8)) != 0;
    } else {
      random_clients(random_client);
      bad = !healthy();
    }
    rest(level == OPENS ? 20 : 100);
  }
  note("%s after %d rounds", bad ? "FAILED" : "done", n);
  printf("%s seed %llu: %d rounds, %s\n", names[level],
         (unsigned long long)seed, n, bad ? "FAILED" : "passed");
  return bad;
}
