# Build image for OpenDuo's libfprint package (fingerprint/libfprint/build-debs.sh):
# arm64 Debian trixie, run under qemu-user (binfmt_misc with the F flag on the
# build machine), as telephony/modemmanager/Dockerfile: native, not cross (the
# source builds its GObject introspection data). The build dependencies come
# from the source's own debian/control (copied into the build context).
FROM --platform=linux/arm64 debian:trixie

ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends \
        build-essential dpkg-dev devscripts fakeroot quilt ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY libfprint/ /tmp/deps/libfprint/
RUN apt-get update -qq \
 && apt-get build-dep -y -qq -P nocheck,nodoc /tmp/deps/libfprint \
 && rm -rf /var/lib/apt/lists/*
