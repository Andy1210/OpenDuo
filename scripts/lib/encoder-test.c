/* SPDX-License-Identifier: MIT */
/*
 * encoder-test WIDTH HEIGHT FRAMES PACE_MS OUT: feed a moving pattern to the
 * iris encoder and write the stream to OUT. PACE_MS 0 = as fast
 * as it goes. In the environment: HEVC=1, CROP=1 (select WIDTH x HEIGHT within
 * the aligned frame), REFMT=1 (then set the OUTPUT format once more), RATE=
 * (bit/s), CBR=1, NOISE=N (0 to N - 1 on top of the pattern), FPS= (30),
 * CAPFIRST=1 (start the CAPTURE queue first). Exit 0: every frame came back,
 * and the drain ended.
 */
#include <errno.h>
#include <fcntl.h>
#include <linux/videodev2.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define NB 6
#define OUT_Q V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE
#define CAP_Q V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE

static int fd;

static void xi(unsigned long req, void *arg, const char *name) {
  if (!ioctl(fd, req, arg))
    return;
  fprintf(stderr, "%s: %s\n", name, strerror(errno));
  exit(1);
}

static struct v4l2_buffer buffer(int type, int index,
                                 struct v4l2_plane *plane) {
  struct v4l2_buffer b = {
      .type = type, .index = index, .memory = V4L2_MEMORY_MMAP, .length = 1};

  memset(plane, 0, sizeof(*plane));
  b.m.planes = plane;
  return b;
}

static struct v4l2_format format(int type, int w, int h, uint32_t pix) {
  struct v4l2_format f = {.type = type};

  f.fmt.pix_mp.width = w;
  f.fmt.pix_mp.height = h;
  f.fmt.pix_mp.pixelformat = pix;
  f.fmt.pix_mp.num_planes = 1;
  xi(VIDIOC_S_FMT, &f, "S_FMT");
  return f;
}

static double now(void) {
  struct timespec t;

  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static int number(const char *name, int otherwise) {
  const char *s = getenv(name);

  return s ? atoi(s) : otherwise;
}

static void control(uint32_t id, int value, const char *name) {
  struct v4l2_control c = {.id = id, .value = value};

  xi(VIDIOC_S_CTRL, &c, name);
}

int main(int argc, char **argv) {
  int fps = number("FPS", 30), noise = number("NOISE", 0);
  uint32_t seed = 1;
  uint32_t codec = getenv("HEVC") ? V4L2_PIX_FMT_HEVC : V4L2_PIX_FMT_H264;
  int w, h, frames, pace, aw, ah, stride, i, q, type, sent = 0, got = 0,
                                                      last = 0, nfree = NB;
  int unused[NB];
  void *map[2][NB];
  struct v4l2_plane plane;
  struct v4l2_buffer b;
  char name[64] = "", path[64];
  int node;
  size_t size, len = 0;
  double start, next;
  FILE *f;

  if (argc != 6)
    return fprintf(stderr, "usage: %s WIDTH HEIGHT FRAMES PACE_MS OUT\n",
                   argv[0]),
           2;
  w = atoi(argv[1]);
  h = atoi(argv[2]);
  frames = atoi(argv[3]);
  pace = atoi(argv[4]);

  /* the nodes' numbers change from boot to boot */
  for (node = 0; node < 64; node++) {
    snprintf(path, sizeof(path), "/sys/class/video4linux/video%d/name", node);
    f = fopen(path, "r");
    if (!f)
      continue;
    if (!fgets(name, sizeof(name), f))
      name[0] = 0;
    fclose(f);
    if (!strncmp(name, "qcom-iris-encoder", 17))
      break;
  }
  if (node == 64)
    return fprintf(stderr, "no iris encoder node\n"), 1;
  snprintf(path, sizeof(path), "/dev/video%d", node);
  f = fopen(argv[5], "wb");
  fd = open(path, O_RDWR | O_NONBLOCK);
  if (!f || fd < 0)
    return perror("open"), 1;

  format(CAP_Q, w, h, codec);
  struct v4l2_format in = format(OUT_Q, w, h, V4L2_PIX_FMT_NV12);
  aw = in.fmt.pix_mp.width;
  ah = in.fmt.pix_mp.height;
  stride = in.fmt.pix_mp.plane_fmt[0].bytesperline;
  size = in.fmt.pix_mp.plane_fmt[0].sizeimage;
  format(CAP_Q, aw, ah, codec);
  if (getenv("CROP")) {
    struct v4l2_selection s = {.type = V4L2_BUF_TYPE_VIDEO_OUTPUT,
                               .target = V4L2_SEL_TGT_CROP,
                               .r = {0, 0, w, h}};
    xi(VIDIOC_S_SELECTION, &s, "S_SELECTION");
  }
  if (getenv("REFMT"))
    format(OUT_Q, w, h, V4L2_PIX_FMT_NV12);
  struct v4l2_streamparm sp = {.type = CAP_Q};
  sp.parm.capture.timeperframe = (struct v4l2_fract){1, fps};
  xi(VIDIOC_S_PARM, &sp, "S_PARM");
  if (getenv("RATE"))
    control(V4L2_CID_MPEG_VIDEO_BITRATE, number("RATE", 0), "RATE");
  if (getenv("CBR"))
    control(V4L2_CID_MPEG_VIDEO_BITRATE_MODE, V4L2_MPEG_VIDEO_BITRATE_MODE_CBR,
            "CBR");

  for (q = 0; q < 2; q++) {
    type = q ? CAP_Q : OUT_Q;
    struct v4l2_requestbuffers r = {
        .count = NB, .type = type, .memory = V4L2_MEMORY_MMAP};

    xi(VIDIOC_REQBUFS, &r, "REQBUFS");
    if (r.count != NB)
      return fprintf(stderr, "got %u buffers, not %d\n", r.count, NB), 1;
    for (i = 0; i < NB; i++) {
      b = buffer(type, i, &plane);
      xi(VIDIOC_QUERYBUF, &b, "QUERYBUF");
      map[q][i] = mmap(NULL, plane.length, PROT_READ | PROT_WRITE, MAP_SHARED,
                       fd, plane.m.mem_offset);
      if (map[q][i] == MAP_FAILED)
        return perror("mmap"), 1;
      if (!q)
        len = plane.length;
    }
  }
  for (i = 0; i < NB; i++) {
    unused[i] = i;
    b = buffer(CAP_Q, i, &plane);
    xi(VIDIOC_QBUF, &b, "QBUF capture");
  }
  type = getenv("CAPFIRST") ? CAP_Q : OUT_Q;
  xi(VIDIOC_STREAMON, &type, "STREAMON, first queue");
  type = getenv("CAPFIRST") ? OUT_Q : CAP_Q;
  xi(VIDIOC_STREAMON, &type, "STREAMON, second queue");

  start = next = now();
  while (!last) {
    while (sent < frames && nfree && now() >= next) {
      uint8_t *y;

      i = unused[--nfree];
      y = map[0][i];
      for (int r = 0; r < ah; r++)
        for (int x = 0; x < stride; x++)
          y[(size_t)r * stride + x] = 16 + ((x + r + sent * 4) & 127);
      for (size_t n = 0; noise && n < (size_t)stride * ah; n++) {
        seed = seed * 1664525 + 1013904223;
        y[n] += (seed >> 24) % noise;
      }
      memset(y + (size_t)stride * ah, 128, size - (size_t)stride * ah);
      b = buffer(OUT_Q, i, &plane);
      plane.bytesused = size;
      plane.length = len;
      b.timestamp.tv_sec = sent / fps;
      b.timestamp.tv_usec = sent % fps * (1000000 / fps);
      xi(VIDIOC_QBUF, &b, "QBUF output");
      next += pace / 1000.0;
      if (++sent == frames) {
        struct v4l2_encoder_cmd stop = {.cmd = V4L2_ENC_CMD_STOP};

        xi(VIDIOC_ENCODER_CMD, &stop, "ENC_CMD_STOP");
      }
    }
    struct pollfd p = {
        .fd = fd, .events = POLLIN | (sent < frames && !nfree ? POLLOUT : 0)};
    int wait = sent < frames && nfree ? 1 + (int)((next - now()) * 1000) : 5000;
    int r = poll(&p, 1, wait < 0 ? 0 : wait);

    if (r < 0 || (r == 0 && wait == 5000) || (p.revents & POLLERR)) {
      fprintf(stderr, "%s: sent %d got %d\n", r ? "poll error" : "timeout",
              sent, got);
      return 1;
    }
    for (;;) {
      b = buffer(OUT_Q, 0, &plane);
      if (ioctl(fd, VIDIOC_DQBUF, &b))
        break;
      unused[nfree++] = b.index;
    }
    b = buffer(CAP_Q, 0, &plane);
    if (ioctl(fd, VIDIOC_DQBUF, &b))
      continue;
    if (plane.bytesused) {
      got++;
      fwrite((char *)map[1][b.index] + plane.data_offset, 1,
             plane.bytesused - plane.data_offset, f);
    }
    if (b.flags & V4L2_BUF_FLAG_LAST) {
      last = 1;
    } else {
      b = buffer(CAP_Q, b.index, &plane);
      xi(VIDIOC_QBUF, &b, "QBUF capture");
    }
  }
  printf("%dx%d (buffer %dx%d) sent %d got %d in %.2f s\n", w, h, aw, ah, sent,
         got, now() - start);
  fclose(f);
  close(fd);
  return got == frames ? 0 : 1;
}
