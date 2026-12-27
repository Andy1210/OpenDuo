// SPDX-License-Identifier: GPL-2.0-only
/* The driver's iris_non_pixel.c, with the secure world and the device tree replaced */

#include <linux/firmware/qcom/qcom_scm.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>

#include "model.h"

#define qcom_scm_assign_mem model_assign_mem
#define of_device_is_compatible(node, name) true
#define device_is_bound(dev) true

#include "iris_non_pixel.c"
