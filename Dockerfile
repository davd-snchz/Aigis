# Imagen del backend de Eclipse con el cliente web ya construido.
#
# Los servidores de modelos (llama-server, parakeet-server, tts-server) y los modelos no
# entran en la imagen: se montan de solo lectura desde el host en sus mismas rutas (ver
# compose.yaml). Están compilados en Arch contra su glibc y sus RUNPATH son absolutos, así
# que la imagen es Arch, para que sus bibliotecas se resuelvan igual que en el host.

# --- Cliente: `npm ci && npm run build` en cliente/ (necesita la marca del submódulo) ---
FROM node:22-bookworm-slim AS cliente
WORKDIR /src/cliente
COPY cliente/package.json cliente/package-lock.json ./
RUN npm ci
COPY vendor/my-space-base/brand /src/vendor/my-space-base/brand
COPY cliente/ ./
RUN npm run build

# --- Backend ---
FROM archlinux:latest

# Vulkan con RADV (dGPU AMD) y las bibliotecas que piden los binarios del host
# (`ldd`: libvulkan, libgomp, libssl.so.3/libcrypto.so.3, brotli, zstd, zlib).
RUN pacman -Syu --noconfirm --needed \
        vulkan-radeon vulkan-icd-loader vulkan-mesa-implicit-layers \
        libgomp openssl-3 brotli zstd zlib curl \
    && pacman -Scc --noconfirm

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Python gestionado por uv (el de .python-version), fuera de HOME y legible por cualquiera.
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1

WORKDIR /app

# Dependencias primero, para que la capa sobreviva a cambios en el código.
# --no-config: ignora cualquier uv.toml del contexto, y con él .python-version, así que la
# versión de Python se pasa a mano. Sin extras: ni torch ni ROCm.
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-config --no-dev --no-install-project --python "$(cat .python-version)"

COPY src/ src/
RUN uv sync --frozen --no-config --no-dev --python "$(cat .python-version)"

COPY config.toml ./
COPY persona/ persona/
COPY --from=cliente /src/cliente/dist cliente/dist

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1

CMD ["eclipse", "servir"]
