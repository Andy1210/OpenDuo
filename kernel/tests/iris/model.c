// SPDX-License-Identifier: GPL-2.0-only
/*
 * The iris driver without a phone: this takes the place of what touches the
 * hardware (registers, power, firmware loading, the secure world) and plays the
 * Gen1 firmware. The rest of the module is the driver's own code.
 *
 * The model reads the command queue, keeps the state that the firmware keeps,
 * and answers. Its real purpose is to complain where the hardware would do harm:
 * a buffer that is too small for the stream, a picture for a session without
 * resources, secure pages taken back while a session has them. It also writes
 * to the first and the last page of every buffer that it uses, so that KASAN
 * sees one that is freed already.
 *
 * It knows no codec. A "bitstream" is a struct model_frame per buffer.
 *
 * What it does NOT know is how the real firmware behaves beyond what the driver
 * and its patches describe.
 */

#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/firmware/qcom/qcom_scm.h>
#include <linux/irq_sim.h>
#include <linux/irqdomain.h>
#include <linux/kthread.h>
#include <linux/module.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/random.h>
#include <media/v4l2-ioctl.h>
#include <media/v4l2-mem2mem.h>

#include "iris_core.h"
#include "iris_firmware.h"
#include "iris_hfi_common.h"
#include "iris_hfi_gen1.h"
#include "iris_hfi_gen1_defines.h"
#include "iris_hfi_queue.h"
#include "iris_instance.h"
#include "iris_platform_common.h"
#include "iris_power.h"
#include "iris_vidc.h"
#include "iris_vpu_buffer.h"
#include "iris_vpu_common.h"
#include "model.h"

#define EOS_ADDRESS 0xdeadb000
#define WATCHDOG BIT(30)
#define MIN_COUNT 4
#define MAX_SESSION 24
#define MAX_QUEUE 80
#define MAX_INTERNAL 8
#define MAX_KEPT 4

static unsigned int violations;
module_param(violations, uint, 0644);
MODULE_PARM_DESC(violations, "what the hardware would have done harm with");
static unsigned int kept;
module_param(kept, uint, 0444);
MODULE_PARM_DESC(kept, "secure pages out there");
static unsigned int delay_us = 200;
module_param(delay_us, uint, 0644);
MODULE_PARM_DESC(delay_us, "longest time that the firmware takes for a command");
static unsigned int crash_every;
module_param(crash_every, uint, 0644);
MODULE_PARM_DESC(crash_every, "one of so many commands crashes the firmware");
static unsigned int mute_every;
module_param(mute_every, uint, 0644);
MODULE_PARM_DESC(mute_every, "one of so many STOP and END commands gets no answer");
static unsigned int late_every;
module_param(late_every, uint, 0644);
MODULE_PARM_DESC(late_every, "one of so many END commands is answered 2 to 6 s later");
static unsigned int hold_every;
module_param(hold_every, uint, 0644);
MODULE_PARM_DESC(hold_every, "one of so many calls holds the lock of its instance for 1.5 s, as an allocation can");
static unsigned int boots;
module_param(boots, uint, 0444);
MODULE_PARM_DESC(boots, "starts of the firmware");

struct queued {
	u32 address, length, offset, filled, tag, flags;
	u32 hi, lo;
};

struct session {
	bool used, encoder, loaded, paused, ending;
	bool flushed, parsed; /* no capture buffer since a flush, but bitstream */
	bool reported; /* the driver has flushed after a change of the format */
	bool no_picture; /* since the start or a flush of the input */
	bool no_reference; /* a picture that needs others stops the firmware */
	bool forgotten; /* a picture that needs others comes out wrong */
	bool leading_wrong; /* the same, behind a recovery point */
	bool flushed_all; /* both sides, and no picture since */
	bool lost_output; /* the next picture is written to nowhere */
	bool stopped; /* and not unloaded yet */
	bool drained; /* the end of a drain, and no picture since */
	bool stands_still; /* flushed then, and not set up again: VP9 gives nothing back */
	/* What VP9 pictures refer to: the last key picture and the last one */
	struct queued refs[2];
	/* Buffers of the format before that the firmware has not given back */
	struct queued kept[MAX_KEPT];
	u32 nkept;
	u32 id, codec;
	/* The stream, or for an encoder both sides of it */
	u32 width, height, raw_width, raw_height, raw_format;
	u32 rate_control, frame_rate, b_frames, layers, max_layers, work_mode;
	unsigned long end_at;
	ktime_t drained_at; /* the end of a drain was reported */
	struct queued in[MAX_QUEUE], out[2][MAX_QUEUE];
	u32 nin, nout[2];
	struct {
		u32 type, address, size;
	} internal[MAX_INTERNAL];
	u32 ninternal;
};

static struct {
	struct iris_core *core;
	struct platform_device *pdev, *secure;
	struct irq_domain *domain;
	struct fwnode_handle *fwnode;
	struct task_struct *thread;
	wait_queue_head_t wait;
	struct mutex lock; /* the state of the firmware */
	bool running, kicked;
	enum { FINE, SYS_ERROR, BITTEN } crashed; /* since the last start */
	struct session session[MAX_SESSION];
	struct iris_inst *shadow; /* for the driver's own size computations */
	u8 packet[IFACEQ_CORE_PKT_SIZE] __aligned(8);
	spinlock_t secure_lock; /* the list of secure pages */
	struct list_head secure_pages;
} model;

struct secure_page {
	struct list_head list;
	phys_addr_t address;
	size_t size;
};

#define violation(fmt, ...) \
	do { \
		violations++; \
		pr_err("MODEL: VIOLATION: " fmt "\n", ##__VA_ARGS__); \
	} while (0)

/* The hardware's access: KASAN complains if nobody owns these pages any more */
static void touch(u32 address, u32 size)
{
	volatile u8 *p;

	if (!size || !pfn_valid(PHYS_PFN(address)) || !pfn_valid(PHYS_PFN(address + size - 1))) {
		violation("access to %x + %x", address, size);
		return;
	}
	p = phys_to_virt(address);
	p[0] = p[0];
	p[size - 1] = p[size - 1];
}

/* --- what the driver calls instead of the hardware --- */

/* For dma_free_attrs(), see the Makefile: freed pages are soon used again, and KASAN is silent then */
void model_free(struct device *dev, size_t size, void *cpu_addr, dma_addr_t address,
		unsigned long attrs)
{
	struct session *s;
	int i;

	for (s = model.session; s < model.session + MAX_SESSION; s++) {
		if (!s->used || !model.running || model.crashed)
			continue;
		for (i = 0; i < ARRAY_SIZE(s->refs); i++)
			if (s->refs[i].address && s->refs[i].address == address)
				violation("a reference picture of session %x is freed", s->id);
		for (i = 0; i < s->nkept; i++)
			if (s->kept[i].address == address)
				violation("a DPB buffer that session %x still has is freed", s->id);
	}
	dma_free_attrs(dev, size, cpu_addr, address, attrs);
}

int model_assign_mem(phys_addr_t address, size_t size, u64 *owner,
		     const struct qcom_scm_vmperm *perm, unsigned int count)
{
	struct secure_page *page, *found = NULL;
	struct session *s;
	int i, j;

	if (perm->vmid == QCOM_SCM_VMID_CP_NON_PIXEL) {
		page = kzalloc(sizeof(*page), GFP_KERNEL);
		if (!page)
			return -ENOMEM;
		page->address = address;
		page->size = size;
		spin_lock(&model.secure_lock);
		list_add(&page->list, &model.secure_pages);
		kept++;
		spin_unlock(&model.secure_lock);
		*owner = BIT_ULL(QCOM_SCM_VMID_CP_NON_PIXEL);
		return 0;
	}

	mutex_lock(&model.lock);
	for (i = 0; model.running && i < MAX_SESSION; i++) {
		s = &model.session[i];
		for (j = 0; s->used && j < s->ninternal; j++) {
			if (s->internal[j].type == HFI_BUFFER_INTERNAL_PERSIST &&
			    s->internal[j].address >= address &&
			    s->internal[j].address < address + size)
				violation("secure pages of session %x taken back", s->id);
		}
	}
	mutex_unlock(&model.lock);

	spin_lock(&model.secure_lock);
	list_for_each_entry(page, &model.secure_pages, list) {
		if (page->address == address)
			found = page;
	}
	if (found) {
		list_del(&found->list);
		kept--;
	}
	spin_unlock(&model.secure_lock);
	if (!found)
		violation("pages taken back that were never given");
	kfree(found);
	*owner = BIT_ULL(QCOM_SCM_VMID_HLOS);
	return 0;
}

static bool is_secure(u32 address)
{
	struct secure_page *page;
	bool found = false;

	spin_lock(&model.secure_lock);
	list_for_each_entry(page, &model.secure_pages, list)
		found |= address >= page->address && address < page->address + page->size;
	spin_unlock(&model.secure_lock);

	return found;
}

/* Called with the lock of the instance held */
int iris_scale_power(struct iris_inst *inst)
{
	if (hold_every && !get_random_u32_below(hold_every))
		msleep(1500);
	return 0;
}

int iris_fw_load(struct iris_core *core)
{
	return 0;
}

int iris_fw_unload(struct iris_core *core)
{
	return 0;
}

int iris_set_hw_state(struct iris_core *core, bool resume)
{
	return 0;
}

int iris_vpu_boot_firmware(struct iris_core *core)
{
	mutex_lock(&model.lock);
	memset(model.session, 0, sizeof(model.session));
	model.running = true;
	model.crashed = FINE;
	boots++;
	mutex_unlock(&model.lock);
	return 0;
}

void iris_vpu_raise_interrupt(struct iris_core *core)
{
	model.kicked = true;
	wake_up(&model.wait);
}

void iris_vpu_clear_interrupt(struct iris_core *core)
{
	if (READ_ONCE(model.crashed) == BITTEN)
		core->intr_status |= WATCHDOG;
}

int iris_vpu_watchdog(struct iris_core *core, u32 intr_status)
{
	return intr_status & WATCHDOG ? -ETIME : 0;
}

int iris_vpu_prepare_pc(struct iris_core *core)
{
	return 0;
}

int iris_vpu_switch_to_hwmode(struct iris_core *core)
{
	return 0;
}

int iris_vpu_power_on(struct iris_core *core)
{
	core->intr_status = 0;
	enable_irq(core->irq);
	return 0;
}

void iris_vpu_power_off(struct iris_core *core)
{
	mutex_lock(&model.lock);
	model.running = false;
	model.crashed = FINE;
	mutex_unlock(&model.lock);
	if (!iris_vpu_watchdog(core, core->intr_status))
		disable_irq(core->irq);
}

static u64 model_calc_freq(struct iris_inst *inst, size_t data_size)
{
	return 0;
}

/* Referenced by the tables of the platforms */
const struct vpu_ops iris_vpu2_ops = { .calc_freq = model_calc_freq };
const struct vpu_ops iris_vpu3_ops = { .calc_freq = model_calc_freq };
const struct vpu_ops iris_vpu33_ops = { .calc_freq = model_calc_freq };
const struct vpu_ops iris_vpu35_ops = { .calc_freq = model_calc_freq };
const struct vpu_ops iris_vpu4x_ops = { .calc_freq = model_calc_freq };

/* --- the firmware --- */

static void raise(void)
{
	irq_set_irqchip_state(model.core->irq, IRQCHIP_STATE_PENDING, true);
}

static void put_message(void *packet)
{
	struct iris_iface_q_info *q = &model.core->message_queue;
	u32 size = *(u32 *)packet, words = size / 4, i, at = q->qhdr->write_idx;
	u32 *ring = q->kernel_vaddr;

	for (i = 0; i < words; i++) {
		ring[at] = ((u32 *)packet)[i];
		at = (at + 1) % (IFACEQ_QUEUE_SIZE / 4);
	}
	mb(); /* the packet before the index */
	q->qhdr->write_idx = at;
	mb(); /* the index before the interrupt */
	raise();
}

/* The next command into model.packet */
static bool get_command(void)
{
	struct iris_iface_q_info *q = &model.core->command_queue;
	u32 at, size, i, *ring = q->kernel_vaddr;

	at = q->qhdr->read_idx;
	if (at == READ_ONCE(q->qhdr->write_idx))
		return false;
	mb(); /* the index before the packet */
	size = ring[at];
	if (size < 8 || size > sizeof(model.packet) || size % 4) {
		violation("a command of %u bytes", size);
		q->qhdr->read_idx = q->qhdr->write_idx;
		return false;
	}
	for (i = 0; i < size / 4; i++) {
		((u32 *)model.packet)[i] = ring[at];
		at = (at + 1) % (IFACEQ_QUEUE_SIZE / 4);
	}
	q->qhdr->read_idx = at;
	return true;
}

static struct session *find_session(u32 id)
{
	int i;

	for (i = 0; i < MAX_SESSION; i++) {
		if (model.session[i].used && model.session[i].id == id)
			return &model.session[i];
	}
	return NULL;
}

/* Every answer with only an error code; room for the longer ones, too */
static void answer(u32 type, u32 id, u32 error)
{
	u32 packet[8] = { sizeof(packet), type, id, error };

	put_message(packet);
}

static void input_done(struct session *s, struct queued *b)
{
	struct hfi_msg_session_empty_buffer_done_pkt p = {
		.shdr.shdr.hdr = { sizeof(p), HFI_MSG_SESSION_EMPTY_BUFFER },
		.shdr.shdr.session_id = s->id,
		.input_tag = b->tag,
		.packet_buffer = b->address,
	};

	put_message(&p);
}

static void output_done(struct session *s, int stream, struct queued *b, u32 filled, u32 flags,
			struct queued *from)
{
	if (s->encoder) {
		struct hfi_msg_session_fbd_compressed_pkt p = {
			.shdr.hdr = { sizeof(p), HFI_MSG_SESSION_FILL_BUFFER },
			.shdr.session_id = s->id,
			.time_stamp_hi = from ? from->hi : 0,
			.time_stamp_lo = from ? from->lo : 0,
			.flags = flags,
			.filled_len = filled,
			.offset = b->offset,
			.output_tag = b->tag,
			.picture_type = HFI_GEN1_PICTURE_IDR,
		};

		put_message(&p);
	} else {
		struct hfi_msg_session_fbd_uncompressed_plane0_pkt p = {
			.shdr.hdr = { sizeof(p), HFI_MSG_SESSION_FILL_BUFFER },
			.shdr.session_id = s->id,
			.stream_id = stream,
			.packet_buffer = b->address,
			.time_stamp_hi = from ? from->hi : 0,
			.time_stamp_lo = from ? from->lo : 0,
			.flags = flags,
			.filled_len = filled,
			.offset = b->offset,
			.output_tag = b->tag,
			.picture_type = HFI_GEN1_PICTURE_IDR,
		};

		put_message(&p);
	}
}

static void drop_first(struct queued *q, u32 *n)
{
	memmove(q, q + 1, --*n * sizeof(*q));
}

static bool is_ref(struct session *s, struct queued *b)
{
	return b->address == s->refs[0].address || b->address == s->refs[1].address;
}

/*
 * Seen on the phone: at a change of the format the firmware keeps the buffers
 * that VP9 pictures refer to, and gives them back with a later flush.
 */
static void flush_dpb(struct session *s)
{
	struct queued kept[MAX_KEPT];
	u32 i, n = 0;

	for (i = 0; i < s->nkept; i++) {
		if (is_ref(s, &s->kept[i]))
			kept[n++] = s->kept[i];
		else
			output_done(s, 0, &s->kept[i], 0, 0, NULL);
	}
	for (i = 0; i < s->nout[0]; i++) {
		if (s->paused && is_ref(s, &s->out[0][i]) && n < MAX_KEPT)
			kept[n++] = s->out[0][i];
		else
			output_done(s, 0, &s->out[0][i], 0, 0, NULL);
	}
	s->nout[0] = 0;
	memcpy(s->kept, kept, sizeof(kept));
	s->nkept = n;
}

static void flush(struct session *s, bool input)
{
	int i;

	while (input && s->nin) {
		input_done(s, &s->in[0]);
		drop_first(s->in, &s->nin);
	}
	if (input)
		memset(s->refs, 0, sizeof(s->refs));
	if (!s->encoder)
		flush_dpb(s);
	for (i = s->encoder ? 0 : 1; i < 2; i++) {
		while (s->nout[i]) {
			output_done(s, i, &s->out[i][0], 0, 0, NULL);
			drop_first(s->out[i], &s->nout[i]);
		}
	}
}

static struct iris_inst *shadow(struct session *s)
{
	struct iris_inst *inst = model.shadow;
	struct v4l2_pix_format_mplane *src = &inst->fmt_src->fmt.pix_mp;
	struct v4l2_pix_format_mplane *dst = &inst->fmt_dst->fmt.pix_mp;

	inst->domain = s->encoder ? ENCODER : DECODER;
	inst->codec = s->codec;
	inst->fw_min_count = MIN_COUNT;
	inst->fw_caps[STAGE].value = s->work_mode;
	if (s->encoder) {
		src->width = ALIGN(s->raw_width, 128);
		src->height = ALIGN(s->raw_height, 32);
		dst->width = s->width;
		dst->height = s->height;
		src->pixelformat = s->raw_format;
		dst->pixelformat = s->codec;
		inst->fw_caps[FRAME_RC_ENABLE].value = s->rate_control != HFI_RATE_CONTROL_OFF;
		inst->hfi_rc_type = s->rate_control;
		inst->fw_caps[B_FRAME].value = s->b_frames;
		inst->hfi_layer_count = s->max_layers;
	} else {
		src->width = s->width;
		src->height = s->height;
		dst->width = ALIGN(s->width, 128);
		dst->height = ALIGN(s->height, 32);
		src->pixelformat = s->codec;
		dst->pixelformat = s->raw_format;
	}
	return inst;
}

static const char *type_name(u32 type)
{
	switch (type) {
	case HFI_BUFFER_INTERNAL_PERSIST: return "ARP";
	case HFI_BUFFER_INTERNAL_PERSIST_1: return "PERSIST";
	case HFI_BUFFER_INTERNAL_SCRATCH: return "BIN";
	case HFI_BUFFER_INTERNAL_SCRATCH_1: return "SCRATCH_1";
	case HFI_BUFFER_INTERNAL_SCRATCH_2: return "SCRATCH_2";
	default: return "?";
	}
}

/* The hardware is about to use this internal buffer */
static void use_internal(struct session *s, u32 type, enum iris_buffer_type driver_type)
{
	u32 need = iris_vpu_buf_size(shadow(s), driver_type), found = 0, i;

	for (i = 0; i < s->ninternal; i++) {
		if (s->internal[i].type != type)
			continue;
		if (found++) {
			violation("session %x has a second %s", s->id, type_name(type));
			continue;
		}
		if (s->internal[i].size < need) {
			violation("%s of %u, the stream %ux%u needs %u", type_name(type),
				  s->internal[i].size, s->width, s->height, need);
			continue;
		}
		if (type == HFI_BUFFER_INTERNAL_PERSIST && !is_secure(s->internal[i].address))
			violation("the ARP buffer of session %x is not secure: a reset", s->id);
		touch(s->internal[i].address, s->internal[i].size);
	}
	if (!found && need)
		violation("session %x has no %s", s->id, type_name(type));
}

static void report_sequence(struct session *s)
{
	struct {
		struct hfi_msg_event_notify_pkt event;
		u32 data[32];
	} __packed p = {
		.event.shdr.hdr.pkt_type = HFI_MSG_EVENT_NOTIFY,
		.event.shdr.session_id = s->id,
		.event.event_id = HFI_EVENT_SESSION_SEQUENCE_CHANGED,
		.event.event_data1 = HFI_EVENT_DATA_SEQUENCE_CHANGED_INSUFFICIENT_BUF_RESOURCES,
		.event.event_data2 = 3,
	};
	u32 *d = p.data;

	*d++ = HFI_PROPERTY_PARAM_FRAME_SIZE;
	*d++ = HFI_BUFFER_OUTPUT;
	*d++ = s->width;
	*d++ = s->height;
	*d++ = HFI_PROPERTY_PARAM_VDEC_PIC_STRUCT;
	*d++ = 1;
	*d++ = HFI_PROPERTY_PARAM_VDEC_DPB_COUNTS;
	*d++ = 8;
	*d++ = 4;
	*d++ = 4;
	*d++ = 4;
	*d++ = MIN_COUNT;
	p.event.shdr.hdr.size = sizeof(p);
	put_message(&p);
}

/* One buffer of the bitstream. False: something is missing for it */
static bool decode(struct session *s)
{
	struct queued *b = &s->in[0], *dpb = &s->out[0][0], *out = &s->out[1][0];
	struct model_frame frame = {};
	struct iris_inst *inst;
	struct queued last;
	bool wrong;
	u32 need, i;

	if (b->address == EOS_ADDRESS) {
		if (!s->nout[1])
			return false;
		/* Before the message: this thread can lose the CPU behind it */
		s->drained_at = ktime_get();
		output_done(s, 1, out, 0, HFI_BUFFERFLAG_EOS, NULL);
		s->drained = true;
		drop_first(s->out[1], &s->nout[1]);
		/* Seen on the phone, with and without a flush behind it */
		if (s->codec == V4L2_PIX_FMT_VP9)
			s->no_reference = true;
		s->forgotten = true;
		memset(s->refs, 0, sizeof(s->refs));
		if (s->codec == V4L2_PIX_FMT_H264 && s->no_picture)
			s->lost_output = true;
		input_done(s, b);
		drop_first(s->in, &s->nin);
		return true;
	}

	touch(b->address, b->length);
	if (b->filled >= sizeof(frame) && b->offset + b->filled <= b->length)
		memcpy(&frame, phys_to_virt(b->address + b->offset), sizeof(frame));
	if ((frame.magic != MODEL_MAGIC && frame.magic != MODEL_MAGIC_INTER &&
	     frame.magic != MODEL_MAGIC_RECOVERY && frame.magic != MODEL_MAGIC_LEADING) ||
	    frame.codec != s->codec ||
	    frame.width < 16 || frame.width > 8192 || frame.height < 16 || frame.height > 8192) {
		input_done(s, b); /* no picture in it */
		drop_first(s->in, &s->nin);
		return true;
	}
	if (frame.width != s->width || frame.height != s->height) {
		s->width = frame.width;
		s->height = frame.height;
		s->paused = true;
		s->reported = false;
		report_sequence(s);
		return false;
	}
	if (!s->nout[0] || !s->nout[1])
		return false;

	s->no_picture = s->flushed_all = s->drained = false;
	if (s->stands_still && s->codec == V4L2_PIX_FMT_VP9)
		violation("session %x can stand still: flushed at the end of a drain", s->id);
	s->stands_still = false;
	if (s->lost_output)
		violation("an H.264 picture is written to nowhere");
	wrong = s->forgotten && frame.magic != MODEL_MAGIC && frame.magic != MODEL_MAGIC_RECOVERY;
	if (frame.magic == MODEL_MAGIC) {
		s->no_reference = s->forgotten = s->leading_wrong = false;
	} else if (frame.magic == MODEL_MAGIC_RECOVERY) {
		s->leading_wrong = s->forgotten;
		s->forgotten = false;
	} else if (frame.magic == MODEL_MAGIC_LEADING) {
		wrong |= s->leading_wrong;
	} else {
		s->leading_wrong = false;
	}
	if (frame.magic != MODEL_MAGIC && s->no_reference)
		violation("a picture in %.4s without its references", (char *)&s->codec);

	if (s->codec == V4L2_PIX_FMT_VP9) {
		if (frame.magic == MODEL_MAGIC)
			memset(s->refs, 0, sizeof(s->refs));
		/* The hardware reads them, KASAN complains if the driver has freed one */
		for (i = 0; i < ARRAY_SIZE(s->refs); i++)
			if (s->refs[i].address)
				touch(s->refs[i].address, s->refs[i].length);
		for (i = 0; i < s->nout[0] && is_ref(s, dpb); i++) {
			last = *dpb;
			drop_first(s->out[0], &s->nout[0]);
			s->out[0][s->nout[0]++] = last;
		}
		if (!s->refs[0].address)
			s->refs[0] = *dpb;
		s->refs[1] = *dpb;
	}

	use_internal(s, HFI_BUFFER_INTERNAL_PERSIST_1, BUF_PERSIST);
	use_internal(s, HFI_BUFFER_INTERNAL_SCRATCH, BUF_BIN);
	use_internal(s, HFI_BUFFER_INTERNAL_SCRATCH_1, BUF_SCRATCH_1);
	inst = shadow(s);
	need = iris_vpu_buf_size(inst, BUF_DPB);
	if (dpb->length < need)
		violation("DPB of %u, %ux%u needs %u", dpb->length, s->width, s->height, need);
	else
		touch(dpb->address, need);
	need = iris_get_buffer_size(inst, BUF_OUTPUT);
	if (out->length < need)
		violation("capture buffer of %u, %ux%u needs %u", out->length, s->width,
			  s->height, need);
	else
		touch(out->address, need);
	if (out->length >= need && pfn_valid(PHYS_PFN(out->address)))
		*(u32 *)phys_to_virt(out->address) = wrong ? MODEL_WRONG : 0;

	/* The reference pictures stay with the firmware, a flush gives them back */
	last = *dpb;
	drop_first(s->out[0], &s->nout[0]);
	s->out[0][s->nout[0]++] = last;
	output_done(s, 1, out, need, 0, b);
	drop_first(s->out[1], &s->nout[1]);
	input_done(s, b);
	drop_first(s->in, &s->nin);
	return true;
}

static bool encode(struct session *s)
{
	struct queued *b = &s->in[0], *out = &s->out[0][0];
	struct iris_inst *inst;
	u32 need;

	if (!s->nout[0])
		return false;
	if (b->address == EOS_ADDRESS) {
		s->drained_at = ktime_get();
		output_done(s, 0, out, 0, HFI_BUFFERFLAG_EOS, NULL);
		drop_first(s->out[0], &s->nout[0]);
		input_done(s, b);
		drop_first(s->in, &s->nin);
		return true;
	}
	if (s->width > s->raw_width || s->height > s->raw_height)
		violation("an upscale from %ux%u to %ux%u: a crash", s->raw_width, s->raw_height,
			  s->width, s->height);
	if (s->layers > s->max_layers)
		violation("%u layers, %u were announced", s->layers, s->max_layers);
	use_internal(s, HFI_BUFFER_INTERNAL_PERSIST, BUF_ARP);
	use_internal(s, HFI_BUFFER_INTERNAL_SCRATCH, BUF_BIN);
	use_internal(s, HFI_BUFFER_INTERNAL_SCRATCH_1, BUF_SCRATCH_1);
	use_internal(s, HFI_BUFFER_INTERNAL_SCRATCH_2, BUF_SCRATCH_2);
	inst = shadow(s);
	need = iris_get_buffer_size(inst, BUF_INPUT);
	if (b->offset + need > b->length)
		violation("raw buffer of %u, %ux%u at %u needs %u", b->length, s->raw_width,
			  s->raw_height, b->offset, need);
	else
		touch(b->address + b->offset, need);
	need = iris_get_buffer_size(inst, BUF_OUTPUT);
	if (out->length < need)
		violation("stream buffer of %u, %ux%u needs %u", out->length, s->width, s->height,
			  need);
	else
		touch(out->address, need);
	output_done(s, 0, out, 100, 0, b);
	drop_first(s->out[0], &s->nout[0]);
	input_done(s, b);
	drop_first(s->in, &s->nin);
	return true;
}

static void set_property(struct session *s, u32 *d)
{
	struct hfi_uncompressed_format_select *format = (void *)&d[1];
	struct hfi_quantization_range_v2 *qp = (void *)&d[1];
	struct hfi_framesize *size = (void *)&d[1];

	if (s->stopped)
		violation("property %x for session %x, which is stopped", d[0], s->id);

	switch (d[0]) {
	case HFI_PROPERTY_PARAM_FRAME_SIZE:
		if (s->encoder && size->buffer_type == HFI_BUFFER_INPUT) {
			s->raw_width = size->width;
			s->raw_height = size->height;
		} else if (s->encoder) {
			s->width = size->width;
			s->height = size->height;
		} else {
			/* Seen on the phone: an assertion, and a write to nowhere */
			if (!size->width || !size->height)
				violation("a size of %ux%u", size->width, size->height);
			s->stands_still = false;
			if (s->loaded && !s->paused && s->parsed)
				violation("new output for bitstream that is parsed");
		}
		break;
	case HFI_PROPERTY_PARAM_UNCOMPRESSED_FORMAT_SELECT:
		if (format->buffer_type == (s->encoder ? HFI_BUFFER_INPUT : HFI_BUFFER_OUTPUT2))
			s->raw_format = format->format == HFI_COLOR_FORMAT_NV12 ?
				V4L2_PIX_FMT_NV12 : V4L2_PIX_FMT_QC08C;
		break;
	case HFI_PROPERTY_PARAM_WORK_MODE:
		s->work_mode = d[1];
		break;
	case HFI_PROPERTY_PARAM_VENC_RATE_CONTROL:
		s->rate_control = d[1];
		break;
	case HFI_PROPERTY_CONFIG_FRAME_RATE:
		s->frame_rate = d[2];
		break;
	case HFI_PROPERTY_CONFIG_VENC_INTRA_PERIOD:
		/* Seen on the phone: reads from nowhere */
		if (d[2] > s->b_frames)
			violation("%u B frames, %u were announced", d[2], s->b_frames);
		break;
	case HFI_PROPERTY_PARAM_VENC_MAX_NUM_B_FRAMES:
		s->b_frames = d[1];
		break;
	case HFI_PROPERTY_PARAM_VENC_LTRMODE:
	case HFI_PROPERTY_CONFIG_VENC_USELTRFRAME:
	case HFI_PROPERTY_CONFIG_VENC_MARKLTRFRAME:
		/* What the firmware does without the reference nobody has seen */
		violation("long term references");
		break;
	case HFI_PROPERTY_PARAM_VENC_SESSION_QP_RANGE_V2:
		if ((qp->min_qp.qp_packed & 0xff) > (qp->max_qp.qp_packed & 0xff))
			violation("a QP from %x to %x", qp->min_qp.qp_packed, qp->max_qp.qp_packed);
		break;
	case HFI_PROPERTY_PARAM_VENC_INTRA_REFRESH:
		if (d[1] != HFI_INTRA_REFRESH_NONE && !d[2])
			violation("a refresh of no block");
		break;
	case HFI_PROPERTY_PARAM_VENC_HIER_P_MAX_NUM_ENH_LAYER:
		if (s->loaded)
			violation("the number of layers of a loaded session");
		if (s->codec != V4L2_PIX_FMT_H264)
			violation("layers for %.4s", (char *)&s->codec);
		s->max_layers = d[1];
		break;
	case HFI_PROPERTY_CONFIG_VENC_HIER_P_ENH_LAYER:
		s->layers = d[1];
		break;
	}
}

static void queue_input(struct session *s, struct queued *b)
{
	if (s->stopped)
		violation("input for session %x, which is stopped", s->id);
	if (s->encoder && !s->loaded)
		violation("a picture for session %x without resources", s->id);
	/* Seen on the phone: a division by it */
	if (s->encoder && !s->frame_rate)
		violation("a picture before the frame rate");
	if (s->flushed && !(b->flags & HFI_BUFFERFLAG_EOS))
		s->parsed = true;
	if (s->nin == MAX_QUEUE)
		violation("too many input buffers");
	else
		s->in[s->nin++] = *b;
}

static void crash(void)
{
	pr_info("MODEL: crash\n");
	model.running = false;
	model.crashed = get_random_u32_below(2) ? SYS_ERROR : BITTEN;
	if (model.crashed == SYS_ERROR)
		answer(HFI_MSG_EVENT_NOTIFY, 0, HFI_EVENT_SYS_ERROR);
}

static bool one_of(unsigned int n)
{
	return n && !get_random_u32_below(n);
}

static void open_session(struct hfi_session_open_pkt *p)
{
	struct session *s;
	int i;

	if (find_session(p->shdr.session_id)) {
		violation("session %x opened twice", p->shdr.session_id);
		return;
	}
	for (i = 0; i < MAX_SESSION && model.session[i].used; i++)
		;
	if (i == MAX_SESSION) {
		answer(HFI_MSG_SYS_SESSION_INIT, p->shdr.session_id, 1);
		return;
	}
	s = &model.session[i];
	memset(s, 0, sizeof(*s));
	s->used = true;
	s->work_mode = STAGE_2;
	s->id = p->shdr.session_id;
	s->encoder = p->session_domain == HFI_SESSION_TYPE_ENC;
	s->codec = p->session_codec == HFI_VIDEO_CODEC_H264 ? V4L2_PIX_FMT_H264 :
		p->session_codec == HFI_VIDEO_CODEC_HEVC ? V4L2_PIX_FMT_HEVC : V4L2_PIX_FMT_VP9;
	answer(HFI_MSG_SYS_SESSION_INIT, s->id, 0);
}

static void sys_command(struct hfi_pkt_hdr *h)
{
	u32 done[8] = { sizeof(done), HFI_MSG_SYS_INIT };

	if (h->pkt_type == HFI_CMD_SYS_INIT)
		put_message(done);
}

static void command(void)
{
	struct hfi_session_hdr_pkt *h = (void *)model.packet;
	u32 type = h->hdr.pkt_type, id = h->session_id, i;
	struct session *s;

	if (type < HFI_CMD_SYS_SESSION_INIT) {
		sys_command(&h->hdr);
		return;
	}
	if (one_of(crash_every)) {
		crash();
		return;
	}
	if (type == HFI_CMD_SYS_SESSION_INIT) {
		open_session((void *)h);
		return;
	}
	s = find_session(id);
	if (!s || s->ending) {
		violation("command %x for the unknown session %x", type, id);
		return;
	}

	switch (type) {
	case HFI_CMD_SYS_SESSION_END:
		if (one_of(late_every)) {
			s->ending = true;
			s->end_at = jiffies + HZ * (2 + get_random_u32_below(5));
			return;
		}
		if (one_of(mute_every)) {
			/* It goes on with the session: the worst that can be */
			s->ending = true;
			s->end_at = 0;
			return;
		}
		s->used = false;
		answer(HFI_MSG_SYS_SESSION_END, id, 0);
		break;
	case HFI_CMD_SESSION_SET_PROPERTY:
		set_property(s, ((struct hfi_session_set_property_pkt *)h)->data);
		break;
	case HFI_CMD_SESSION_SET_BUFFERS: {
		struct hfi_session_set_buffers_pkt *p = (void *)h;

		if (s->ninternal == MAX_INTERNAL) {
			violation("too many internal buffers");
			break;
		}
		s->internal[s->ninternal].type = p->buffer_type;
		s->internal[s->ninternal].address = p->buffer_info[0];
		s->internal[s->ninternal++].size = p->buffer_size;
		touch(p->buffer_info[0], p->buffer_size);
		break;
	}
	case HFI_CMD_SESSION_RELEASE_BUFFERS: {
		struct hfi_session_release_buffer_pkt *p = (void *)h;

		for (i = 0; i < s->ninternal; i++) {
			if (s->internal[i].address == p->buffer_info[0])
				break;
		}
		if (i == s->ninternal)
			violation("release of a buffer that is not there");
		else
			s->internal[i] = s->internal[--s->ninternal];
		answer(HFI_MSG_SESSION_RELEASE_BUFFERS, id, 0);
		break;
	}
	case HFI_CMD_SESSION_LOAD_RESOURCES:
		if (s->loaded)
			violation("session %x loaded twice", id);
		s->loaded = true;
		s->no_picture = true;
		s->forgotten = s->leading_wrong = s->flushed_all = s->lost_output = false;
		s->drained = s->stands_still = false;
		s->no_reference = s->codec == V4L2_PIX_FMT_VP9;
		answer(HFI_MSG_SESSION_LOAD_RESOURCES, id, 0);
		break;
	case HFI_CMD_SESSION_START:
		answer(HFI_MSG_SESSION_START, id, 0);
		break;
	case HFI_CMD_SESSION_CONTINUE:
		s->paused = false;
		break;
	case HFI_CMD_SESSION_STOP:
		memset(s->refs, 0, sizeof(s->refs));
		/* Seen on the phone, after a drain without a flush */
		if (!s->paused)
			flush(s, false);
		s->stopped = true;
		s->nin = s->nout[0] = s->nout[1] = s->nkept = 0;
		s->paused = false;
		if (!one_of(mute_every))
			answer(HFI_MSG_SESSION_STOP, id, 0);
		break;
	case HFI_CMD_SESSION_RELEASE_RESOURCES:
		s->loaded = s->flushed = s->parsed = s->stopped = false;
		answer(HFI_MSG_SESSION_RELEASE_RESOURCES, id, 0);
		break;
	case HFI_CMD_SESSION_FLUSH:
		if (!s->loaded)
			violation("a flush of session %x without resources", id);
		s->flushed = true;
		/* Seen on the phone, in most runs of a slow client */
		s->stands_still |= s->drained && !s->encoder;
		s->reported = s->paused;
		s->parsed = false;
		/* Seen on the phone: 1 of some 30,000 of them was never answered */
		if (((struct hfi_session_flush_pkt *)h)->flush_type != HFI_FLUSH_ALL &&
		    ktime_us_delta(ktime_get(), s->drained_at) < 900)
			violation("a flush while session %x ends a drain", id);
		if (((struct hfi_session_flush_pkt *)h)->flush_type == HFI_FLUSH_ALL) {
			if (!s->no_picture)
				s->forgotten = true;
			s->no_picture = s->flushed_all = true;
			s->lost_output = false;
		} else if (!s->flushed_all) {
			s->lost_output = false; /* enough for a stream that it has not seen */
		}
		flush(s, ((struct hfi_session_flush_pkt *)h)->flush_type == HFI_FLUSH_ALL);
		answer(HFI_MSG_SESSION_FLUSH, id, 0);
		break;
	case HFI_CMD_SESSION_EMPTY_BUFFER:
		if (s->encoder) {
			struct hfi_session_empty_buffer_uncompressed_pkt *p = (void *)h;

			queue_input(s, &(struct queued){
				.address = p->packet_buffer, .length = p->alloc_len,
				.offset = p->offset, .filled = p->filled_len, .tag = p->input_tag,
				.hi = p->time_stamp_hi, .lo = p->time_stamp_lo });
		} else {
			struct hfi_session_empty_buffer_compressed_pkt *p = (void *)h;

			queue_input(s, &(struct queued){
				.address = p->packet_buffer, .length = p->alloc_len,
				.offset = p->offset, .filled = p->filled_len, .tag = p->input_tag,
				.flags = p->flags,
				.hi = p->time_stamp_hi, .lo = p->time_stamp_lo });
		}
		break;
	case HFI_CMD_SESSION_FILL_BUFFER: {
		struct hfi_session_fill_buffer_pkt *p = (void *)h;
		u32 stream = s->encoder ? 0 : p->stream_id;

		if (s->stopped)
			violation("a buffer for session %x, which is stopped", id);
		if (s->encoder && !s->loaded)
			violation("a buffer for session %x without resources", id);
		/* Seen on the phone: an error that ends the session */
		if (!s->encoder && s->paused && s->reported)
			violation("a capture buffer during a change of the format");
		s->flushed = s->parsed = false;
		if (stream > 1 || s->nout[stream] == MAX_QUEUE)
			violation("too many output buffers");
		else
			s->out[stream][s->nout[stream]++] = (struct queued){
				.address = p->packet_buffer, .length = p->alloc_len,
				.offset = p->offset, .tag = p->output_tag };
		break;
	}
	default:
		violation("unknown command %x", type);
	}
}

/* With the lock held. True: there may be more to do at once */
static bool work(void)
{
	bool more = false;
	int i;

	if (get_command()) {
		command();
		more = true;
	}
	for (i = 0; model.running && i < MAX_SESSION; i++) {
		struct session *s = &model.session[i];

		if (!s->used)
			continue;
		if (s->ending) {
			if (s->end_at && time_after(jiffies, s->end_at)) {
				s->used = false;
				answer(HFI_MSG_SYS_SESSION_END, s->id, 0);
			}
			continue;
		}
		if (s->loaded && !s->paused && s->nin)
			more |= s->encoder ? encode(s) : decode(s);
	}
	return more;
}

static int model_thread(void *unused)
{
	struct iris_hfi_queue_header *q;
	bool more;

	while (!kthread_should_stop()) {
		mutex_lock(&model.lock);
		model.kicked = false;
		more = model.running && work();
		/* The line of the real one stays up until the queue is empty */
		q = model.core->message_queue.qhdr;
		if (model.crashed == BITTEN ||
		    ((model.running || model.crashed) && q && q->read_idx != q->write_idx))
			raise();
		mutex_unlock(&model.lock);
		if (more && delay_us && !get_random_u32_below(4))
			usleep_range(1, delay_us + 1);
		else if (!more)
			wait_event_timeout(model.wait, model.kicked || kthread_should_stop(), 1);
		else
			cond_resched();
	}
	return 0;
}

/* --- the device --- */

static void model_error_handler(struct work_struct *work)
{
	struct iris_core *core = container_of(work, struct iris_core, sys_error_handler.work);

	iris_core_deinit(core);
	iris_core_init(core);
}

static int model_node(struct iris_core *core, struct video_device **node, const char *name,
			 const struct v4l2_ioctl_ops *ops)
{
	struct video_device *vdev = video_device_alloc();
	int ret;

	if (!vdev)
		return -ENOMEM;
	strscpy(vdev->name, name, sizeof(vdev->name));
	vdev->release = video_device_release;
	vdev->fops = core->iris_v4l2_file_ops;
	vdev->ioctl_ops = ops;
	vdev->vfl_dir = VFL_DIR_M2M;
	vdev->v4l2_dev = &core->v4l2_dev;
	vdev->device_caps = V4L2_CAP_VIDEO_M2M_MPLANE | V4L2_CAP_STREAMING;
	ret = video_register_device(vdev, VFL_TYPE_VIDEO, -1);
	if (ret) {
		video_device_release(vdev);
		return ret;
	}
	video_set_drvdata(vdev, core);
	*node = vdev;
	return 0;
}

static int model_pm(struct device *dev)
{
	return 0;
}

static const struct dev_pm_ops model_pm_ops = { SET_RUNTIME_PM_OPS(model_pm, model_pm, NULL) };

static struct platform_driver model_driver = {
	.driver = { .name = "iris-model", .pm = &model_pm_ops },
};

static int model_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct iris_core *core;
	int ret;

	core = kzalloc(sizeof(*core), GFP_KERNEL);
	if (!core)
		return -ENOMEM;
	model.core = core;
	core->dev = dev;
	core->state = IRIS_CORE_DEINIT;
	mutex_init(&core->lock);
	init_completion(&core->core_init_done);
	core->response_packet = kzalloc(IFACEQ_CORE_PKT_SIZE, GFP_KERNEL);
	INIT_LIST_HEAD(&core->instances);
	INIT_LIST_HEAD(&core->non_pixel_deferred);
	INIT_DELAYED_WORK(&core->sys_error_handler, model_error_handler);
	core->iris_platform_data = &sm8250_data;
	core->iris_firmware_desc = core->iris_platform_data->firmware_desc_gen1;
	core->iris_firmware_data = core->iris_firmware_desc->firmware_data;
	core->non_pixel_pdev = model.secure;

	model.shadow = kzalloc(sizeof(*model.shadow), GFP_KERNEL);
	model.shadow->fmt_src = kzalloc(sizeof(struct v4l2_format), GFP_KERNEL);
	model.shadow->fmt_dst = kzalloc(sizeof(struct v4l2_format), GFP_KERNEL);
	model.shadow->core = core;

	model.fwnode = irq_domain_alloc_named_fwnode("iris-model");
	model.domain = irq_domain_create_sim(model.fwnode, 1);
	if (IS_ERR(model.domain))
		return PTR_ERR(model.domain);
	core->irq = irq_create_mapping(model.domain, 0);
	ret = request_threaded_irq(core->irq, iris_hfi_isr, iris_hfi_isr_handler,
				   IRQF_NO_AUTOEN, "iris", core);
	if (ret)
		return ret;

	iris_init_ops(core);
	ret = dma_coerce_mask_and_coherent(dev, core->iris_platform_data->dma_mask);
	if (ret)
		return ret;
	dma_set_max_seg_size(dev, DMA_BIT_MASK(32));
	ret = v4l2_device_register(dev, &core->v4l2_dev);
	if (ret)
		return ret;
	platform_set_drvdata(pdev, core);
	pm_runtime_set_autosuspend_delay(dev, 50);
	pm_runtime_use_autosuspend(dev);
	pm_runtime_enable(dev);

	model.thread = kthread_run(model_thread, NULL, "iris-firmware");
	if (IS_ERR(model.thread))
		return PTR_ERR(model.thread);

	ret = model_node(core, &core->vdev_dec, "qcom-iris-decoder", core->iris_v4l2_ioctl_ops_dec);
	if (ret)
		return ret;
	return model_node(core, &core->vdev_enc, "qcom-iris-encoder",
			     core->iris_v4l2_ioctl_ops_enc);
}

/* Only ever loaded: the machine is switched off after the tests */
static int __init model_init(void)
{
	int ret;

	mutex_init(&model.lock);
	init_waitqueue_head(&model.wait);
	spin_lock_init(&model.secure_lock);
	INIT_LIST_HEAD(&model.secure_pages);
	ret = platform_driver_register(&model_driver);
	if (ret)
		return ret;
	model.secure = platform_device_register_simple("iris-model-secure", -1, NULL, 0);
	if (IS_ERR(model.secure))
		return PTR_ERR(model.secure);
	ret = dma_coerce_mask_and_coherent(&model.secure->dev, 0x25800000 - 1);
	if (ret)
		return ret;
	model.pdev = platform_device_register_simple("iris-model", -1, NULL, 0);
	if (IS_ERR(model.pdev))
		return PTR_ERR(model.pdev);
	return model_probe(model.pdev);
}
module_init(model_init);

MODULE_DESCRIPTION("The iris driver on a model of its firmware");
MODULE_LICENSE("GPL");
