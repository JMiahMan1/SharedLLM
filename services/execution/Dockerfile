ARG BASE_IMAGE=ghcr.io/jmiahman1/sharedllm-base:latest
FROM ${BASE_IMAGE} AS base
# This service's own libraries (timezonefinder for the household time zone).
# Whisper is left out: the base image installs it without triton (about 900 MB
# of GPU compilers this CPU stack never uses), and installing it by name again
# would bring triton back.
COPY services/execution/requirements.txt /tmp/execution-requirements.txt
RUN grep -v '^openai-whisper' /tmp/execution-requirements.txt > /tmp/execution-requirements-no-whisper.txt \
    && pip install --no-cache-dir -r /tmp/execution-requirements-no-whisper.txt \
    && ! pip show triton >/dev/null 2>&1
# Layer order matters for size. Everything heavy (apt, browsers, models) comes
# first and depends on nothing in the repo, so CI reuses it from cache; the
# per-commit build args and the source copy come LAST. With GIT_SHA declared up
# here, every RUN carried it and every commit rebuilt ~8 GB of unchanged layers
# that each deploy then had to pull.
WORKDIR /app
ENV PYTHONPATH=/app
# TTS runtime: pykokoro (Kokoro ONNX) replaces the legacy kokoro-onnx engine.
# Installed explicitly here because the shared base image still ships kokoro-onnx.
# Pinned exactly: 0.10 removed KokoroPipeline and SSMD support outright, and an
# unpinned upgrade is what left read-aloud unable to import its own engine.
RUN pip install --no-cache-dir "pykokoro[cpu]==0.10.4"
EXPOSE 8003
ENV PYTHONUNBUFFERED=1

# Execution-specific: media processing, packet capture, device discovery tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    tshark \
    snmp \
    arp-scan \
    curl \
    ca-certificates \
    jq \
    libnss-mdns \
    pandoc \
    texlive-latex-base \
    texlive-latex-recommended \
    texlive-latex-extra \
    texlive-fonts-recommended \
    imagemagick \
    ghostscript \
    && rm -rf /var/lib/apt/lists/*
# mDNS (.local) name resolution for host-networked services (vision OCR proxy
# at <llm-host>.local:11434 etc.): mirror the host's nsswitch so
# .local names resolve the same way the host does.
RUN sed -i 's/^hosts:.*/hosts:          files mdns4_minimal [NOTFOUND=return] dns/' /etc/nsswitch.conf

# GitHub CLI (gh), used by the gh workspace tool (repo create, PRs, issues).
# Authentication is injected at runtime via the GH_TOKEN env (no credential store).
RUN set -eux; \
    ARCH="$(uname -m)"; \
    if [ "$ARCH" = "x86_64" ]; then GH_ARCH="amd64"; else GH_ARCH="$ARCH"; fi; \
    # Pinned: the unauthenticated "latest release" API call is rate-limited on
    # shared CI runners and failed builds (403).
    GH_VERSION="v2.63.2"; \
    # GitHub's release downloads answer 504 now and then on CI: retry, don't fail the build.
    curl -fsSL --retry 6 --retry-all-errors --retry-delay 10 --connect-timeout 30 \
      "https://github.com/cli/cli/releases/download/${GH_VERSION}/gh_${GH_VERSION#v}_linux_${GH_ARCH}.tar.gz" -o /tmp/gh.tar.gz; \
    tar -xzf /tmp/gh.tar.gz -C /tmp; \
    mv "/tmp/gh_${GH_VERSION#v}_linux_${GH_ARCH}/bin/gh" /usr/local/bin/gh; \
    rm -rf /tmp/gh.tar.gz "/tmp/gh_${GH_VERSION#v}_linux_${GH_ARCH}"; \
    gh --version

# YouTube (play a video on a TV, handlers/video.py): yt-dlp runs YouTube's signature and
# "n" challenges as JavaScript, so it needs a JS runtime and the solver scripts. Without
# one every download failed ("No supported JavaScript runtime could be found"). deno is
# the runtime yt-dlp enables by default; yt-dlp[default] brings the matching yt-dlp-ejs
# scripts, so nothing is fetched at play time. All three are pinned together: a YouTube
# player change can need a newer yt-dlp and yt-dlp-ejs, bumped as a pair (checked
# 2026-11-24: 2026.10.21 failed every "n" challenge, 2026.11.23 + ejs 0.8.0 extracted).
RUN set -eux; \
    DENO_VERSION="v2.5.6"; \
    curl -fsSL --retry 6 --retry-all-errors --retry-delay 10 --connect-timeout 30 \
      "https://github.com/denoland/deno/releases/download/${DENO_VERSION}/deno-$(uname -m)-unknown-linux-gnu.zip" \
      -o /tmp/deno.zip; \
    python3 -c "import zipfile; zipfile.ZipFile('/tmp/deno.zip').extract('deno', '/usr/local/bin')"; \
    chmod 0755 /usr/local/bin/deno; rm -f /tmp/deno.zip; deno --version; \
    pip install --no-cache-dir "yt-dlp[default]==2026.11.23" "yt-dlp-ejs==0.8.0"; \
    python3 -c "import yt_dlp, yt_dlp_ejs; print('yt-dlp', yt_dlp.version.__version__)"

# Install Playwright Chromium browser and system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-liberation \
    fonts-noto-cjk \
    libglib2.0-0 \
    libnss3 \
    libatk-bridge2.0-0 \
    libcups2 \
    libdrm2 \
    libxkbcommon0 \
    libxcomposite1 \
    libxdamage1 \
    libxrandr2 \
    libgbm1 \
    libpango-1.0.0 \
    libcairo2 \
    libasound2 \
    libxshmfence1 \
    libgtk-3-0 \
    && rm -rf /var/lib/apt/lists/*
# Install camoufox browser for anti-bot evasion FIRST: it pins a specific
# playwright version, so any playwright install must come after it.
RUN pip install --no-cache-dir camoufox
ENV XDG_CACHE_HOME=/home/sharedllm/.cache
# Build camoufox browser cache at build time, then make it world-writable so uid 1000 can create files at runtime
# camoufox downloads its browser and fingerprint model from GitHub releases,
# which time out (504) now and then on CI: try a few times before failing.
# camoufox authenticates its GitHub API calls with GITHUB_TOKEN when it is set
# (pkgman.py): CI passes the workflow token as an optional build secret, so it is
# never stored in the image; a build without it (a laptop) is anonymous as before.
RUN --mount=type=secret,id=github_token,required=false \
    if [ -s /run/secrets/github_token ]; then export GITHUB_TOKEN="$(cat /run/secrets/github_token)"; fi; \
    mkdir -p /home/sharedllm/.cache/camoufox && touch /home/sharedllm/.cache/camoufox/.0.5_FLAG && \
    for attempt in 1 2 3 4 5; do \
      python -m camoufox sync && python -m camoufox fetch && break; \
      if [ "$attempt" = 5 ]; then exit 1; fi; \
      echo "camoufox download failed (attempt $attempt), retrying"; sleep $((attempt * 15)); \
    done && \
    chmod -R a+rwX /home/sharedllm/.cache/camoufox
# NOTE: /etc/resolv.conf is bind-mounted read-only by the buildkit daemon, so it
# cannot be modified at build time. A custom resolv.conf (services/execution/
# resolv.conf) is bind-mounted over it at runtime via docker-compose so .local
# hostnames resolve through the gateway's dnsmasq (DNS sync service target).

# Install Playwright Chromium LAST (after camoufox), so the downloaded browser
# revision matches the final playwright version at runtime. Installed into the
# runtime HOME cache (/home/sharedllm) so uid 1000 (PUID:PGID, HOME=/home/sharedllm)
# can find it, then made world-writable so the runtime user can manage it.
ENV HOME=/home/sharedllm
RUN mkdir -p /home/sharedllm/.cache && playwright install chromium && chmod -R a+rwX /home/sharedllm/.cache/ms-playwright

# Ensure the runtime HOME dir is owned by the runtime user (uid 1000). Without
# this, docker auto-creates the /home/sharedllm volume-mount point as root:755,
# and camoufox/firefox hang at startup (~180s) failing to create ~/.camoufox
# and the fontconfig cache.
# Not recursive: the browser caches below it were already made world-writable
# in the steps that created them, and a recursive chown in its own layer
# rewrote every one of their files -- a 3.2 GB duplicate of the browsers.
RUN mkdir -p /home/sharedllm/.cache \
    && chown 1000:1000 /home/sharedllm /home/sharedllm/.cache \
    && chmod a+rwX /home/sharedllm /home/sharedllm/.cache

# Pre-download the Whisper base model so realtime STT verification
# (audiobook audio->text feedback loop, STTRequest tool) works offline at runtime.
# whisper.base_model download writes to $HOME/.cache/whisper; force the directory
# into the runtime home and leave it world-writable so uid 1000 can read it.
RUN python3 -c \
    "import whisper; _ = whisper.load_model('base')" \
    && mkdir -p /home/sharedllm/.cache/whisper \
    && chown -R 1000:1000 /home/sharedllm/.cache/whisper && chmod -R a+rwX /home/sharedllm/.cache/whisper

# Voice signatures (services/execution/voiceprint.py): Resemblyzer's GE2E
# encoder, weights inside the package, on the CPU torch Whisper already pulled
# in. --no-deps because its metadata pins torch/typing versions this image does
# not need changed; librosa/scipy and the WebRTC VAD are what it imports.
RUN pip install --no-cache-dir "librosa==0.11.0" "scipy==1.17.1" "webrtcvad-wheels==2.0.14.post1" \
    && pip install --no-cache-dir --no-deps "resemblyzer==0.1.4" \
    && python3 -c "from resemblyzer import VoiceEncoder; VoiceEncoder('cpu', verbose=False)"

# WebReadRequest / StorageFileReadRequest (services/execution/pdf_text.py):
# PDF text with pypdf, and a web page's main article with trafilatura.
RUN pip install --no-cache-dir "pypdf==6.21.4" "trafilatura==2.4.0" \
    && python3 -c "import pypdf, trafilatura"

# Per-commit layers last: the build stamp and the source (~14 MB).
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown
ARG SERVICE_NAME=execution
ENV GIT_SHA=${GIT_SHA}
ENV BUILD_DATE=${BUILD_DATE}
ENV SERVICE_NAME=${SERVICE_NAME}
COPY . .

CMD ["uvicorn", "services.execution.main:app", "--host", "0.0.0.0", "--port", "8003"]
