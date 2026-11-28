# Plan A: squeezing VRAM for an 8 GB card

Measured 2026-11-28 on i7-14700KF, RTX 5060 Ti 8 GB, 16 GB DDR4-2666,
Windows 11 26200, driver 621.40, Series S + DLSS quality + 30 fps cap.

## The problem the logs named

A run that ended after 10m20s left this behind:

```
Game Running Time: 0h:10m:20s
Frame: 5233
Streaming Requests: 264
TileHeap: used (3878Mb) - total (3977Mb)
Game Physical: 1288410240/1339031552
Pool: 267235648/270532592
Current SRL State: Prestream
```

`TileHeap` had 99 MB free, 264 streaming requests were queued, and the
game was still in `Prestream`. The card was out of room, so textures
could not reach it and the title stopped.

The frame line of the same session:

```
13.8 fps, 72.5 ms/frame (53.9 preparing: copies 26.2 ms 40.7 MB,
textures 1.5 ms 8.6 MB; 0.0 on the GPU; 14.4 copying back 1.0 MB),
3375 draws/frame, dropped 398 without a host pipe
```

0.0 ms on the GPU against 53.9 ms preparing: the card was waiting for the
CPU, not the other way round. Every frame also dropped around 400 draws
for want of a host pipeline.

## What was tried

| Configuration | avg fps | median frame | worst frame | stability |
| --- | --- | --- | --- | --- |
| Stock defaults | 18.3 | 69 ms | 2590 ms | stopped at 10m20s |
| **Plan A** | **20.8** | **56 ms** | **635 ms** | **299 s, no stop** |
| Plan B (source patch) | 18.3 | 83 ms | 1778 ms | 299 s, no stop |

Plan A is the official binary with environment variables only. Nothing
was patched, so it is safe to try and trivial to undo.

## Plan A switches

The idea is to give the streaming queue every byte the card can spare.

```powershell
# Textures: as little as the title will take
VICTORY_TEXTURE_BUDGET_MB=1024
VICTORY_CARD_ROOM_FOR_TARGETS_MB=512
VICTORY_HELD_LEVELS=1
VICTORY_LEVELS_MIN_KB=512
VICTORY_KEEP_FREED=0

# A hard ceiling on this process, with room left for the system
VICTORY_LOCAL_BUDGET_MB=5120
VICTORY_LOCAL_RESERVE_MB=1024

# No prefetch: every texture is fetched when a draw wants it
VICTORY_UPLOAD_AHEAD=0
VICTORY_TEXTURE_STAGE_MS=50

# The uploading thread is what a frame waits for
VICTORY_PIPELINE_WORKERS=8
VICTORY_PIPELINE_WAIT_MS=16
VICTORY_PASSES_HOT=1
VICTORY_FAST_CORES=3
```

The full 53 are in `config/planA.json`.

## Why Plan B did not win

Upstream `resource.rs` keeps 3072 MiB of the card for render targets that
may yet be made. Its own comment says what that costs:

> the rest of the 3,072 MB (990 MB at the first world frame, 160-640 MB
> in play) stayed reserved for targets that never came while thousands of
> textures waited for room

A source patch lowering that reserve to 512 MiB stopped the run ending,
but VRAM then filled anyway (5549 MB average, 7850 MB peak against 6480
in Plan A) and the median frame grew to 83 ms. The reserve and the texture
budget hold each other in check through `resource::room`; moving one
alone just moves the pressure. **Not adopted.**

## Two source patches kept out of the shipped build

Both were built and tested, and both are recorded here rather than
shipped, because neither paid for itself:

1. **Upload buffer pooling** in `host::upload_buffer`. One session logged
   9994 `no upload buffer` warnings, all `E_OUTOFMEMORY (0x8007000E)`,
   mostly 256 KiB, each one a texture that never reached the card. A pool
   keyed by size class took that count to **0** and kept it there, but the
   average frame did not move. Useful for stability, not for speed.
2. **Streamline directory lookup**: the default was a build machine path
   (`C:\dev\sdk\streamline-sdk-v2.14.16\bin\x64`). Looking beside
   `victory.exe` for `nvidia-sdk\Streamline\bin\x64` lets a double click
   find DLSS without any environment variable. Kept separately.

## How to verify

The three lines that decide it, in the newest log under
`%LOCALAPPDATA%\victory\logs`:

```powershell
# 1. Did the card run out?
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "no upload buffer" | Measure-Object

# 2. How much of the card do textures hold?
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "host copies of the levels viewed" | Select-Object -Last 1

# 3. Where the frame goes
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "ms/frame \(" | Select-Object -Last 5
```

A healthy run has `0` for (1), a tile heap with room in (2), and
`preparing` close to the frame time with little `on the GPU` in (3) --
which is where this port stands on an 8 GB card.
