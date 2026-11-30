---
name: storage-saving
description: Investigate Docker and WSL disk usage, safely reclaim project build cache, prevent oversized Python images, and verify Windows storage recovery.
---

# Docker and WSL storage saving

Use this skill when investigating disk exhaustion, large container images,
Docker build cache, or reclaiming Windows storage occupied by WSL.
This guide is not authorization to delete data or interrupt services.

## Diagnose before cleaning

Distinguish RAM, Linux filesystem usage, Windows disk usage, and Docker cache:

```bash
free -h
df -h /
df -h /mnt/c
docker system df
docker buildx du --verbose
docker compose ps --all
```

Check `/mnt/c` only when present. Free space inside a WSL filesystem does not
mean its virtual disk has released equivalent space on Windows. Docker image
and cache figures can overlap; do not add them as independent disk usage.
Do not interpret an early image size during export as its final size.

Identify large build records by ID, description, creation time, and parent
relationships. Confirm that they belong to the current task, not another
project. Inspect an image without starting the application or accessing AWS:

```bash
docker run --rm --network none --entrypoint sh IMAGE -c \
  'du -sh /app/.venv /root/.cache/uv /var/lib/apt/lists'
```

Replace `IMAGE` with the verified local image. Paths depend on its Dockerfile.
Do not build another large image merely to diagnose storage exhaustion.

## Lessons verified in this project

- The application source was only hundreds of kilobytes. Most space came from
  Python dependencies, especially PyTorch, NVIDIA/CUDA libraries, and Triton.
- One image contained about 6.8 GiB in its virtual environment plus 6.3 GiB
  in the uv archive cache. `UV_LINK_MODE=copy` and an ordinary `uv sync`
  retained additional package copies inside the image.
- Repeated builds left distinct large cache records. Editing a file copied
  before dependency installation can invalidate that expensive layer.
- Removing an obsolete dependency layer reclaimed roughly 14 GB inside
  Linux, but Windows free space did not immediately increase.
- A successful trim reported many free blocks, yet Windows still required
  virtual disk compaction. Later verification showed about 15 GB free on C:.

These are historical observations, not current sizes or guaranteed savings.
Measure again on every run.

## Clean only verified, authorized targets

Preserve database volumes, uploads, credentials, running containers, and other
projects. Never use `docker compose down -v` for storage cleanup.
Avoid broad system prune, image removal, or deleting virtual environments
unless their exact scope and consequences have been explicitly approved.

Check installed command options first. Buildx supports selective cache removal:

```bash
docker buildx prune --help
docker buildx prune --force --filter id=VERIFIED_RECORD_ID
```

Replace the placeholder with an inspected obsolete record ID. If removal
reports zero bytes, check its child records. Remove only verified obsolete
children first, then their parent, inspecting the result after each step.
Do not widen the cleanup filter merely because the first attempt freed nothing.
Cache removal can make future builds slower.

## Prevent recurrence when image changes are requested

- Use a BuildKit cache mount for uv so package cache is outside image layers,
  or use uv's no-cache mode. Keep dependency installation reproducible.
- Deleting cache in a later Docker layer does not remove it from earlier
  layers. Change the installation layer instead.
- Consider compatible CPU-only PyTorch packages when GPU execution is not
  required. Verify Docling behavior, dependency resolution, and tests before
  changing providers or removing GPU libraries.
- Remove dependencies only after verifying they are not needed by runtime
  code or transitive consumers. Do not silently drop document formats.
- Keep frequently changed application files out of the dependency-install
  cache key where practical, and exclude secrets and uploads from build context.
- Rebuild only with sufficient host disk space; verify actual image size,
  application import, startup, and existing behavior.

## Recover Windows space from WSL

After Linux cleanup, trim free blocks with the secure sudo prompt:

```bash
sudo -A fstrim -v /
```

The reported trimmed amount is not proof of Windows space recovered. Compare
`df -h /mnt/c` before and after. Report authentication failures explicitly.

If Windows space remains low, obtain permission for WSL downtime and identify
the distribution with `wsl.exe --list --verbose`. Inspect `wsl.exe --help` for
supported compaction options; do not assume all versions support them.
For versions with native compaction, run from Windows PowerShell outside WSL:

```powershell
wsl --manage Ubuntu --compact
```

Replace `Ubuntu` with the verified distribution name. Compaction may stop WSL
and terminate an assistant running inside it. Prefer user execution from
Windows; do not blindly retry an interrupted command or shut down other users'
services. Avoid manually modifying or deleting the VHDX.

## Verify and report

Recheck Linux and Windows free space, Docker storage, and expected services.
For this project's default local API:

```bash
docker compose ps
curl --max-time 10 -sS -o /dev/null -w 'API HTTP %{http_code}\n' \
  http://127.0.0.1:8000/docs
```

Use the configured port if different. HTTP 200 confirms this endpoint only,
not full Bedrock functionality. Report reclaimed space, remaining host space,
preserved resources, and any incomplete or interrupted operation.
