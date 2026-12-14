ARG BASE_IMAGE=ghcr.io/jmiahman1/sharedllm-base:latest
FROM ${BASE_IMAGE} AS base
# This service's own libraries (asyncpg for nearby places, timezonefinder for
# the household time zone). The base image does not read requirements.txt, so
# without this line they were missing from the image. Before the source copy
# so a code change reuses this layer.
COPY services/geo/requirements.txt /tmp/geo-requirements.txt
RUN pip install --no-cache-dir -r /tmp/geo-requirements.txt
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown
ARG SERVICE_NAME=geo
ENV GIT_SHA=${GIT_SHA}
ENV BUILD_DATE=${BUILD_DATE}
ENV SERVICE_NAME=${SERVICE_NAME}
WORKDIR /app
ENV PYTHONPATH=/app
COPY . .
EXPOSE 8009
ENV PYTHONUNBUFFERED=1

CMD ["uvicorn", "services.geo.main:app", "--host", "0.0.0.0", "--port", "8009"]
