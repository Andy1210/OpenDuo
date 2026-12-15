# Build image for OpenDuo's ModemManager package (telephony/modemmanager/build-debs.sh):
# arm64 Debian trixie, run under qemu-user (binfmt_misc with the F flag on the
# build machine). Native, not cross: the source builds its GObject
# introspection data and Vala bindings, which a cross-build cannot make
# without extra wrappers. The build dependencies come from the source's own
# debian/control (copied into the build context by build-debs.sh).
FROM --platform=linux/arm64 debian:trixie

ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends \
        build-essential dpkg-dev devscripts fakeroot quilt ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY modemmanager/ /tmp/deps/modemmanager/
RUN apt-get update -qq \
 && apt-get build-dep -y -qq -P nocheck,nodoc /tmp/deps/modemmanager \
 && rm -rf /var/lib/apt/lists/*
