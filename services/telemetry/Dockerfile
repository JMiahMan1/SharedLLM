ARG BASE_IMAGE=ghcr.io/jmiahman1/sharedllm-base:latest
FROM ${BASE_IMAGE} AS base
# This service's own libraries (pywebpush for Web Push, timezonefinder for the
# household time zone). The base image does not read requirements.txt, so Web
# Push was disabled. Before the build args so a code change reuses this layer.
COPY services/telemetry/requirements.txt /tmp/telemetry-requirements.txt
RUN pip install --no-cache-dir -r /tmp/telemetry-requirements.txt
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown
ARG SERVICE_NAME=telemetry
ENV GIT_SHA=${GIT_SHA}
ENV BUILD_DATE=${BUILD_DATE}
ENV SERVICE_NAME=${SERVICE_NAME}
WORKDIR /app
ENV PYTHONPATH=/app
COPY . .
ENV PYTHONUNBUFFERED=1

EXPOSE 11438

CMD ["python", "services/telemetry/main.py"]
