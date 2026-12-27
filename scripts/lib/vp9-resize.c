/* SPDX-License-Identifier: MIT */
/*
 * vp9-resize WIDTHxHEIGHTxFRAMES...: a VP9 stream (IVF, to stdout) from raw
 * I420 frames on stdin, which changes its size at each part without a key frame
 * (the pictures are predicted from scaled ones). The first part has to be the
 * largest. ffmpeg cannot make such a stream. For scripts/lib/make-streams.py.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vpx/vp8cx.h>
#include <vpx/vpx_encoder.h>

static void le(uint8_t *p, uint32_t v, int n) {
  while (n--)
    *p++ = v, v >>= 8;
}

static void die(const char *what) {
  fprintf(stderr, "vp9-resize: %s\n", what);
  exit(1);
}

static void write_packets(vpx_codec_ctx_t *codec, uint32_t *count) {
  const vpx_codec_cx_pkt_t *pkt;
  vpx_codec_iter_t iter = NULL;
  uint8_t head[12] = {0};

  while ((pkt = vpx_codec_get_cx_data(codec, &iter))) {
    if (pkt->kind != VPX_CODEC_CX_FRAME_PKT)
      continue;
    if (*count && pkt->data.frame.flags & VPX_FRAME_IS_KEY)
      die("a key frame at a change");
    le(head, pkt->data.frame.sz, 4);
    le(head + 4, (*count)++, 4);
    fwrite(head, 1, sizeof(head), stdout);
    fwrite(pkt->data.frame.buf, 1, pkt->data.frame.sz, stdout);
  }
}

int main(int argc, char **argv) {
  uint8_t header[32] = "DKIF\0\0\x20\0VP90";
  vpx_codec_enc_cfg_t cfg;
  vpx_codec_ctx_t codec;
  uint32_t count = 0, all = 0;
  unsigned int w, h, n, i, plane, row;
  int64_t pts = 0;
  int part;

  if (argc < 2 || sscanf(argv[1], "%ux%ux%u", &w, &h, &n) != 3)
    die("usage: WxHxFRAMES...");
  if (vpx_codec_enc_config_default(vpx_codec_vp9_cx(), &cfg, 0))
    die("no configuration");
  cfg.g_w = w;
  cfg.g_h = h;
  cfg.g_timebase.num = 1;
  cfg.g_timebase.den = 30;
  cfg.g_threads = 1;
  cfg.g_lag_in_frames = 0;
  cfg.rc_end_usage = VPX_CBR;
  cfg.rc_target_bitrate = 1500;
  cfg.kf_mode = VPX_KF_DISABLED;
  if (vpx_codec_enc_init(&codec, vpx_codec_vp9_cx(), &cfg, 0))
    die("no encoder");
  if (vpx_codec_control(&codec, VP8E_SET_CPUUSED, 8))
    die("cpu-used");
  le(header + 12, w, 2);
  le(header + 14, h, 2);
  le(header + 16, 30, 4);
  le(header + 20, 1, 4);
  for (part = 1; part < argc; part++) {
    unsigned int pw, ph;

    if (sscanf(argv[part], "%ux%ux%u", &pw, &ph, &n) != 3)
      die("WxHxFRAMES");
    all += n;
  }
  le(header + 24, all, 4);
  fwrite(header, 1, sizeof(header), stdout);
  for (part = 1; part < argc; part++) {
    vpx_image_t *img;

    if (sscanf(argv[part], "%ux%ux%u", &w, &h, &n) != 3)
      die("WxHxFRAMES");
    cfg.g_w = w;
    cfg.g_h = h;
    if (vpx_codec_enc_config_set(&codec, &cfg))
      die("the size was refused");
    img = vpx_img_alloc(NULL, VPX_IMG_FMT_I420, w, h, 16);
    if (!img)
      die("no memory");
    for (i = 0; i < n; i++) {
      for (plane = 0; plane < 3; plane++) {
        unsigned int pw = plane ? (w + 1) / 2 : w, ph = plane ? (h + 1) / 2 : h;

        for (row = 0; row < ph; row++)
          if (fread(img->planes[plane] + row * img->stride[plane], 1, pw,
                    stdin) != pw)
            die("too few frames");
      }
      if (vpx_codec_encode(&codec, img, pts++, 1, 0, VPX_DL_REALTIME))
        die("encode");
      write_packets(&codec, &count);
    }
    vpx_img_free(img);
  }
  if (count != all || fflush(stdout))
    die("cannot write");
  vpx_codec_destroy(&codec);
  return 0;
}
