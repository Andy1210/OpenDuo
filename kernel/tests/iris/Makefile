# SPDX-License-Identifier: GPL-2.0-only
# An external module out of the driver's sources (copied here by "run") and the
# model. Not there: probe, firmware, power, resources and the VPU operations
iris-model-y := model.o non_pixel.o iris_buffer.o iris_common.o iris_core.o iris_ctrls.o \
	iris_hfi_common.o iris_hfi_gen1.o iris_hfi_gen1_command.o iris_hfi_gen1_response.o \
	iris_hfi_gen2.o iris_hfi_gen2_command.o iris_hfi_gen2_packet.o iris_hfi_gen2_response.o \
	iris_hfi_queue.o iris_platform_vpu2.o iris_state.o iris_utils.o iris_vidc.o iris_vb2.o \
	iris_vdec.o iris_venc.o iris_vpu_buffer.o
# The model looks at what the driver frees
CFLAGS_iris_buffer.o := -Ddma_free_attrs=model_free
obj-m := iris-model.o
