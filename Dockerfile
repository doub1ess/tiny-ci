FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    build-essential make git ca-certificates \
    dpkg-dev fakeroot binutils file \
    lcov gcovr \
    ccache \
    curl \
    && rm -rf /var/lib/apt/lists/*

ENV CC="ccache gcc" \
    CCACHE_DIR="/ccache" \
    CCACHE_MAXSIZE="200M"

WORKDIR /work

