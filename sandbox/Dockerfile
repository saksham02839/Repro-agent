# Repro Agent sandbox image.
#
# The base image is pinned by digest at build time: after pulling the exact
# image, pass its digest, e.g.
#   docker build --build-arg BASE_IMAGE=debian:12-slim@sha256:<digest> -f sandbox/Dockerfile sandbox/
# `make verify-docker` builds with the default tag; pin the digest on the
# machine that builds the final image (docs/VERIFICATION.md).

ARG BASE_IMAGE=debian:12-slim
FROM ${BASE_IMAGE}

# Toolchain for the C/C++ target adapters: clang+gcc with sanitizers (libFuzzer
# is bundled with clang on Debian and enabled via -fsanitize=fuzzer), cmake,
# make, git. Nothing else — the sandbox is deliberately minimal so a
# compromised model has little to reach for.
RUN apt-get update && apt-get install -y --no-install-recommends \
        clang \
        gcc \
        g++ \
        cmake \
        make \
        git \
        curl \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

# AFL++ is installed from source so the version is explicit and reproducible.
ARG AFLPP_VERSION=4.09b
RUN cd /tmp \
    && curl -fsSL "https://github.com/AFLplusplus/AFLplusplus/archive/refs/tags/v${AFLPP_VERSION}.tar.gz" \
        | tar xz \
    && cd "AFLplusplus-${AFLPP_VERSION}/util/afl-compiler-wrapper" \
    && make && make install \
    && rm -rf /tmp/AFLplusplus*

# Non-root user (the backend also runs containers as nobody:65534).
RUN useradd --system --uid 65534 --no-create-home nobody || true

WORKDIR /workspace
