# Two more ideas, measured and rejected

2026-11-28, i7-14700KF / RTX 5060 Ti 8 GB / 16 GB DDR4-2666, Windows 11,
same `w24` profile and picture settings throughout.

Both were tried on this machine because the frame line points at one number:

```
408 ms/frame, 274 draws
  (174.8 preparing: copies 67.4 ms 90.8 MB, textures 2.8 ms 12.6 MB;
   5.2 on the GPU;
   10.9 copying back 0.3 MB)
```

That is a streaming frame -- 27.5 times the 68 ms of a normal one, with 382
draws dropped for want of a host pipeline (none being made). Two thirds of it
is 90.8 MB going through `copies`.

## Idea 1: raise the frame interval cap

`README` says the 30 frames a second were the title's own interval, found and
lifted, and `frame.rs` documents `VICTORY_FRAME_INTERVAL_US` as the way to set
it. If the cap were still binding, a shorter interval would show more frames.

| `VICTORY_FRAME_INTERVAL_US` | fps avg | fps median | frame |
| --- | --- | --- | --- |
| unset (baseline) | 13.1 | 13 | 77 ms |
| 33333 (30 a second) | 5.6 | 7 | 140 ms |
| 20000 (50 a second) | 4.5 | 5 | 366 ms |
| 16667 (60 a second) | 7.1 | 8 | 147 ms |
| 1000 (no wait) | 6.7 | 8 | 176 ms |

Setting it is strictly worse. It replaces the title's own pacing with ours and
loses whatever the title overlaps against it. **The layer is not capped; 13 fps
is how fast it renders.**

## Idea 2: batch the small copies

`join_copies` (`VICTORY_JOIN_COPIES`, off by default) merges a copy with the
one recorded before it, but only when the two run on exactly. A world frame
records some 14,000 copies of about 480 bytes each, and most do not run on.

`CopyGather` in `host.rs` keeps a copy of 4 KiB or less and adds the next one
that begins exactly where the last ended, up to 1 MiB. Only the memory move is
joined: the write watch, the port's note and the send are still told per step.

| Build | fps avg | fps median | fps max | frame |
| --- | --- | --- | --- | --- |
| `VICTORY_JOIN_SMALL=0` | 11.6 | 14 | 15 | 72 ms |
| `VICTORY_JOIN_SMALL=1` (default) | 12.0 | 13 | 16 | 74 ms |

**Nothing.** The difference is inside the run-to-run spread on this machine.

### Why

`copy_mapped` is already one `rep movsb` -- the kernel round trip was removed
before this fork and the module doc says so:

> `copy` is one `rep movsb`. A fault in it is taken by the handler of
> `crate::watch` ... VICTORY_SAFE_COPY=0: through the kernel, as before.

So 14,000 calls cost about 14,000 times a few tens of nanoseconds, well under
a millisecond. The 67.4 ms is the 90.8 MB itself:

```
90.8 MB / 67.4 ms = 1347 MB/s
```

On one DIMM of DDR4-2666 (`Controller1-ChannelA-DIMM0`, about 21 GB/s peak,
roughly half that for a read-then-write pattern) with the write watch and the
guard handler in the path, 1.3 GB/s is the speed of the copy, not a bug in it.

## What the two experiments together establish

Neither pacing nor call overhead is the limit. The frame is bus-bound, and the
three hardware facts that bound it are in `docs/PERF-BUILD.md`: one DIMM,
PCIe Gen4 x8, and 8 GB of VRAM at 97.5 per cent occupancy in play.

## Reproduce

```powershell
# the gather, A/B, both on the LTO+native build
$env:VICTORY_JOIN_SMALL = '0'; .\GTA6启动器.bat    # off
Remove-Item Env:\VICTORY_JOIN_SMALL; .\GTA6启动器.bat  # on (default)
```
