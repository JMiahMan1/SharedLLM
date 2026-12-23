ARG BASE_IMAGE=ghcr.io/jmiahman1/sharedllm-base:latest
FROM ${BASE_IMAGE} AS base
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown
ARG SERVICE_NAME=video
ENV GIT_SHA=${GIT_SHA}
ENV BUILD_DATE=${BUILD_DATE}
ENV SERVICE_NAME=${SERVICE_NAME}
WORKDIR /app
ENV PYTHONPATH=/app
COPY services/video/requirements.txt /tmp/video-requirements.txt
RUN pip install --no-cache-dir -r /tmp/video-requirements.txt
COPY . .
EXPOSE 8014
ENV PYTHONUNBUFFERED=1

CMD ["uvicorn", "services.video.main:app", "--host", "0.0.0.0", "--port", "8014"]