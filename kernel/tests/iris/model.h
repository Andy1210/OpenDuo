/* SPDX-License-Identifier: GPL-2.0-only */
/* What the model of the firmware and its test programs agree on */
#ifndef IRIS_MODEL_H
#define IRIS_MODEL_H

/*
 * The first byte is that of a VP9 key picture, or of another one. In H.264 and
 * HEVC a NAL unit behind the structure tells it, for the driver.
 */
#define MODEL_MAGIC 0x32304453
#define MODEL_MAGIC_INTER 0x32304457
/* A picture that can be a start, and those behind it that need older ones */
#define MODEL_MAGIC_RECOVERY 0x32304458
#define MODEL_MAGIC_LEADING 0x32304459

/* In a picture that was decoded without its references */
#define MODEL_WRONG 0xbad0bad0

/* A picture in the only "codec" that the model knows */
struct model_frame {
	__u32 magic;
	__u32 codec; /* the V4L2 format that the client has set */
	__u32 width;
	__u32 height;
};

#ifdef __KERNEL__
struct qcom_scm_vmperm;
struct device;

int model_assign_mem(phys_addr_t address, size_t size, u64 *owner,
		     const struct qcom_scm_vmperm *perm, unsigned int count);
void model_free(struct device *dev, size_t size, void *cpu_addr, dma_addr_t address,
		unsigned long attrs);
#endif

#endif
