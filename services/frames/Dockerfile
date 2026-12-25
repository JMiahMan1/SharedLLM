ARG BASE_IMAGE=ghcr.io/jmiahman1/sharedllm-base:latest

# Build the unframeo client from a pinned commit.  The licence files travel with
# the binary (see the final stage).
FROM golang:1.26-alpine AS unframeo-build
ARG UNFRAMEO_COMMIT=4c5815eb314e1fde80805724b7bf7db506bc24b5
RUN apk add --no-cache git ca-certificates
WORKDIR /src
RUN git init unframeo \
    && cd unframeo \
    && git remote add origin https://github.com/borje/unframeo.git \
    && git fetch --depth 1 origin "${UNFRAMEO_COMMIT}" \
    && git checkout --detach FETCH_HEAD
WORKDIR /src/unframeo
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/unframeo ./cmd/unframeo
RUN mkdir -p /out/licences && cp LICENSE /out/licences/ && cp LICENSE /out/ \
    && if [ -f NOTICE ]; then cp NOTICE /out/licences/ && cp NOTICE /out/; fi

FROM ${BASE_IMAGE} AS base
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown
ARG SERVICE_NAME=frames
ENV GIT_SHA=${GIT_SHA}
ENV BUILD_DATE=${BUILD_DATE}
ENV SERVICE_NAME=${SERVICE_NAME}
WORKDIR /app
ENV PYTHONPATH=/app

COPY services/frames/requirements.txt /tmp/frames-requirements.txt
RUN pip install --no-cache-dir -r /tmp/frames-requirements.txt

COPY --from=unframeo-build /out/unframeo /out/LICENSE /usr/local/bin/
COPY --from=unframeo-build /out/licences/ /usr/local/share/unframeo/

COPY . .
EXPOSE 8015

ENV PYTHONUNBUFFERED=1

CMD ["uvicorn", "services.frames.main:app", "--host", "0.0.0.0", "--port", "8015"]
