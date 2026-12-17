// SPDX-License-Identifier: GPL-2.0-only
/*
 * kmkey: a debug module of the Surface Duo 2's fingerprint bring-up.
 *
 * The fingerprint TA (fpcrel) checks the hardware auth tokens of enrolment
 * with a key it gets from keymaster64. keymaster64 is started by the boot
 * firmware through the legacy QSEECOM interface and is not reachable through
 * QTEE's QSEEComCompat objects (lookupTA: not a compat app), so this module
 * asks it the stock HAL's one question over the legacy SCM calls that
 * mainline's qcom_scm exports (CONFIG_QCOM_QSEECOM):
 *
 *   APP_LOOKUP("keymaster64"), then APP_SEND of a 64-byte request
 *   { KEYMASTER_GET_AUTH_TOKEN_KEY (0x205), auth type fingerprint (2) }
 *   with a 960-byte response { s32 status, u32 offset, u32 length, ... }.
 *
 * The answer is the key encapsulated for the fingerprint TA (a QSEE
 * inter-app message only that TA can open). It is handed to root through
 * debugfs (duo2-kmkey/authkey, 0400: { s32 status, u32 length, blob }) and
 * never logged. No other keymaster command exists here.
 *
 * It does not create the qcom_qseecom device (the machine allowlist of
 * qcom_scm stays as it is), so no QSEECOM client such as uefisecapp binds.
 */
#include <linux/debugfs.h>
#include <linux/firmware/qcom/qcom_scm.h>
#include <linux/firmware/qcom/qcom_tzmem.h>
#include <linux/fs.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/sizes.h>
#include <linux/slab.h>

#define KM_APP_NAME	      "keymaster64"
#define KM_GET_AUTH_TOKEN_KEY 0x205
#define KM_AUTH_FINGERPRINT   2
#define KM_REQ_SIZE	      64
#define KM_RSP_SIZE	      960

struct kmkey_answer {
	s32 status;
	u32 len;
	u8 blob[];
};

static struct qcom_tzmem_pool *kmkey_pool;
static struct dentry *kmkey_dir;
static DEFINE_MUTEX(kmkey_lock);

static int kmkey_fetch(struct kmkey_answer **out, size_t *out_size)
{
	struct kmkey_answer *ans;
	u32 app_id, off, len;
	__le32 *req, *rsp;
	s32 status;
	int ret;

	ret = qcom_scm_qseecom_app_get_id(KM_APP_NAME, &app_id);
	if (ret) {
		pr_info("kmkey: %s lookup: %d\n", KM_APP_NAME, ret);
		return ret;
	}

	req = qcom_tzmem_alloc(kmkey_pool, KM_REQ_SIZE, GFP_KERNEL);
	rsp = qcom_tzmem_alloc(kmkey_pool, KM_RSP_SIZE, GFP_KERNEL);
	if (!req || !rsp) {
		ret = -ENOMEM;
		goto out;
	}
	memset(req, 0, KM_REQ_SIZE);
	memset(rsp, 0, KM_RSP_SIZE);
	req[0] = cpu_to_le32(KM_GET_AUTH_TOKEN_KEY);
	req[1] = cpu_to_le32(KM_AUTH_FINGERPRINT);

	ret = qcom_scm_qseecom_app_send(app_id, req, KM_REQ_SIZE, rsp,
					KM_RSP_SIZE);
	if (ret) {
		pr_info("kmkey: app %u: send: %d\n", app_id, ret);
		goto out;
	}

	status = le32_to_cpu(rsp[0]);
	off = le32_to_cpu(rsp[1]);
	len = le32_to_cpu(rsp[2]);
	if (status)
		len = 0;
	if (len && (off < 12 || off > KM_RSP_SIZE || len > KM_RSP_SIZE - off)) {
		pr_info("kmkey: app %u: status %d, bad key placement %u+%u\n",
			app_id, status, off, len);
		ret = -EBADMSG;
		goto out;
	}
	pr_info("kmkey: app %u: status %d, encapsulated key %u bytes\n", app_id,
		status, len);

	ans = kzalloc_flex(*ans, blob, len);
	if (!ans) {
		ret = -ENOMEM;
		goto out;
	}
	ans->status = status;
	ans->len = len;
	memcpy(ans->blob, (u8 *)rsp + off, len);
	*out = ans;
	*out_size = struct_size(ans, blob, len);
out:
	if (rsp) {
		memzero_explicit(rsp, KM_RSP_SIZE);
		qcom_tzmem_free(rsp);
	}
	if (req)
		qcom_tzmem_free(req);
	return ret;
}

struct kmkey_file {
	struct kmkey_answer *ans;
	size_t size;
};

static int kmkey_open(struct inode *inode, struct file *file)
{
	struct kmkey_file *kf;
	int ret;

	kf = kzalloc_obj(*kf);
	if (!kf)
		return -ENOMEM;

	mutex_lock(&kmkey_lock);
	ret = kmkey_fetch(&kf->ans, &kf->size);
	mutex_unlock(&kmkey_lock);
	if (ret) {
		kfree(kf);
		return ret;
	}
	file->private_data = kf;
	return 0;
}

static ssize_t kmkey_read(struct file *file, char __user *buf, size_t count,
			  loff_t *ppos)
{
	struct kmkey_file *kf = file->private_data;

	return simple_read_from_buffer(buf, count, ppos, kf->ans, kf->size);
}

static int kmkey_release(struct inode *inode, struct file *file)
{
	struct kmkey_file *kf = file->private_data;

	kfree_sensitive(kf->ans);
	kfree(kf);
	return 0;
}

static const struct file_operations kmkey_fops = {
	.owner = THIS_MODULE,
	.open = kmkey_open,
	.read = kmkey_read,
	.release = kmkey_release,
	.llseek = default_llseek,
};

static int __init kmkey_init(void)
{
	struct qcom_tzmem_pool_config config = {
		.policy = QCOM_TZMEM_POLICY_STATIC,
		.initial_size = SZ_8K,
	};

	kmkey_pool = qcom_tzmem_pool_new(&config);
	if (IS_ERR(kmkey_pool))
		return PTR_ERR(kmkey_pool);

	kmkey_dir = debugfs_create_dir("duo2-kmkey", NULL);
	debugfs_create_file("authkey", 0400, kmkey_dir, NULL, &kmkey_fops);
	return 0;
}

static void __exit kmkey_exit(void)
{
	debugfs_remove_recursive(kmkey_dir);
	qcom_tzmem_pool_free(kmkey_pool);
}

module_init(kmkey_init);
module_exit(kmkey_exit);
MODULE_DESCRIPTION("Debug: the fingerprint auth-token key of keymaster64");
MODULE_LICENSE("GPL");
