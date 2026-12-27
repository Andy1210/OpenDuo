# QEMU and what goes into the initramfs, for kernel/tests/iris/run
FROM debian:trixie
RUN apt-get update && apt-get install -y --no-install-recommends \
        bc bison busybox-static cpio flex gcc kmod libc6-dev libelf-dev libssl-dev make \
        perl python3 qemu-system-x86 xz-utils \
    && rm -rf /var/lib/apt/lists/*
