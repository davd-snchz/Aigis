# The image of Eclipse's backend with the web client already built.
#
# The model servers (llama-server, parakeet-server, tts-server) and the models don't go
# into the image: they are mounted read-only from the host at the same paths (see
# compose.yaml). They are built on Arch against its glibc and their RUNPATHs are absolute,
# so the image is Arch, for their libraries to resolve as on the host.

# --- Client: `npm ci && npm run build` in client/ (it needs the brand from the submodule) ---
FROM node:22-bookworm-slim AS client
WORKDIR /src/client
COPY client/package.json client/package-lock.json ./
RUN npm ci
COPY vendor/my-space-base/brand /src/vendor/my-space-base/brand
COPY client/ ./
RUN npm run build

# --- Backend ---
FROM archlinux:latest

# Vulkan with RADV (AMD dGPU) and the libraries the host's binaries ask for
# (`ldd`: libvulkan, libgomp, libssl.so.3/libcrypto.so.3, brotli, zstd, zlib).
RUN pacman -Syu --noconfirm --needed \
        vulkan-radeon vulkan-icd-loader vulkan-mesa-implicit-layers \
        libgomp openssl-3 brotli zstd zlib curl \
    && pacman -Scc --noconfirm

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Python managed by uv (the one in .python-version), outside HOME and readable by anyone.
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1

WORKDIR /app

# Dependencies first, so the layer survives code changes.
# --no-config: ignores any uv.toml in the context, and with it .python-version, so the
# Python version is passed by hand. No extras: neither torch nor ROCm.
COPY pyproject.toml uv.lock .python-version README.md LICENSE ./
RUN uv sync --frozen --no-config --no-dev --no-install-project --python "$(cat .python-version)"

COPY src/ src/
RUN uv sync --frozen --no-config --no-dev --python "$(cat .python-version)"

COPY config.toml ./
COPY persona/ persona/
COPY --from=client /src/client/dist client/dist

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1

CMD ["eclipse", "serve"]
