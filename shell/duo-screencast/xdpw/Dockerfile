# Cross-build image for OpenDuo's xdg-desktop-portal-wlr package
# (shell/duo-screencast/xdpw/build-debs.sh): x86_64 host, arm64 Debian trixie target. The
# build dependencies come from the source's own debian/control (copied into the build
# context by build-debs.sh).
FROM debian:trixie

ARG DEBIAN_FRONTEND=noninteractive
RUN dpkg --add-architecture arm64 \
 && apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends \
        build-essential crossbuild-essential-arm64 dpkg-dev fakeroot ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY xdpw/ /tmp/deps/xdpw/
RUN apt-get update -qq \
 && apt-get build-dep -y -qq -a arm64 -P cross,nocheck,nodoc /tmp/deps/xdpw \
 && rm -rf /var/lib/apt/lists/*
