# Running heavy jobs next to Jarvis

Jarvis runs on a small host (4 CPUs, 15 GB RAM) together with the whole
service stack. A heavy job that is allowed to use all of it, or that can push
the services into swap, takes the site down: on 2026-12-09 an unconstrained
North America tile build put the host at load 12 and filled the 8 GB of swap,
the gateway's five-second identity lookup timed out, and chat and the APIs
returned 503 until the build was stopped.

Heavy jobs (tile builds, imports, reindexing, model evaluation) must run
through `scripts/run_heavy_job.sh`. It puts the job in its own container with
hard cgroup limits and yields to the services.

## Usage

```
./scripts/run_heavy_job.sh --name <name> [options] -- docker run <normal docker run args...>
```

The command after `--` must start with `docker run`; the runner re-runs it with
its own name and limits. Example, the North America tile build:

```
./scripts/run_heavy_job.sh --name tilemaker-na --cpus 2 --memory 4g -- \
  docker run --rm -w /data \
    -v /home/jeremiah/SharedLLM/osm-extracts:/data \
    -v /home/jeremiah/SharedLLM/tilemaker-config:/cfg \
    ghcr.io/systemed/tilemaker:master \
    --input /data/north-america-latest.osm.pbf \
    --output /data/north-america-latest.pmtiles \
    --config /cfg/config.json --process /cfg/process.lua --store /data --threads 2
```

The North America run used `config-na.json` (the ocean shapefile capped at
z10) and `--bbox -180,5,-10,85`; see `docs/MAP_GAPS.md` for why. It took about
10.5 hours at 2 CPUs. The watchdog paused it three times when the gateway
readiness dipped; across the ~11 hours around the build the gateway logged 2
`Identity service unreachable` timeouts and 13 5xx responses, versus 124
timeouts in 16 minutes during the unconstrained incident.

Options:

| Option | Default | What it does |
|---|---|---|
| `--name` | required | Container is named `sharedllm-job-<name>` so it is easy to find and stop. |
| `--cpus` | `2` | Hard CPU cap. The other two cores stay with the services. |
| `--memory` | `4g` | Hard memory cap, page cache included. The job cannot push the services into swap. |
| `--swap` | same as `--memory` | The job gets no swap. |
| `--cpu-shares` | `128` | Under contention the services (1024) get eight times the CPU weight. |
| `--io-weight` | `100` | Disk weight against the services' 500, so their SQLite and logs stay responsive. |
| `--detach` | off | Start in the background (caps still apply, no watchdog). |
| `--no-watch` | off | Foreground without the readiness watchdog. |
| `--force` | off | Skip the preflight checks. |

## Guardrails

Preflight refuses to start when the gateway's `/health/ready` does not say
`READY`, when available memory does not cover `--memory` plus 1 GiB, or when
the one-minute load is above twice the CPU count.

In foreground mode a watchdog polls the gateway every 20 seconds. When it is
not `READY` twice in a row the job is paused (`docker pause`); it resumes when
the gateway recovers. A job can therefore never keep the site down even if a
limit is mis-sized.

## Limits that fit this host

- CPU: 2 of 4 cores maximum. Never give a background job all cores.
- Memory: 4 GB is the practical ceiling while the services hold ~10 GB. The
  kernel already has 8 GB of swap in use from the incident; do not add more
  memory pressure.
- Disk: `--io-weight 100` keeps the services ahead of the job. Avoid jobs that
  write many small files at once.

If a job does not fit in those limits, do not raise them on the production
host. Run it on the desktop (`jeremiah-home-desktop.local`) or another
machine, split the input (for example one US state instead of North America),
or schedule it for a maintenance window.

## Monitoring

```
docker stats --no-stream sharedllm-job-<name>
docker logs -f sharedllm-job-<name>
curl -s http://127.0.0.1:11435/health/ready | head -c 400
uptime; free -h
```

If the gateway logs `Identity service unreachable` or the readiness endpoint
stops saying `READY`, the watchdog pauses the job; check `docker inspect
-f '{{.State.Status}}' sharedllm-job-<name>` and stop the job if it does not
recover.
