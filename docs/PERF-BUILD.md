# Build flags nobody tried: LTO on the translation layer

2026-11-28, i7-14700KF / RTX 5060 Ti 8 GB / 16 GB DDR4-2666, Windows 11.
Same profile (`w24`), same launch flags, same picture settings in all rows.

## The finding

`Cargo.toml` shipped cargo's defaults for release: 16 codegen units and no
link-time optimisation. On a 21-crate, 210,000-line layer whose hot path
crosses every one of those crates (`victory-shader` emits, `victory-gpu`
submits, `victory-hle` intercepts), both settings cost real time.

```toml
[profile.release]
debug = "line-tables-only"
# PATCH perf
lto = "fat"
codegen-units = 1
panic = "abort"
opt-level = 3
```

## Measured

| Build | fps avg | fps median | fps max | frame median | draws avg |
| --- | --- | --- | --- | --- | --- |
| release, defaults (10.99 MB) | 13.1 | 13 | 18 | 77 ms | 3526 |
| **+ fat LTO + CU=1 (8.09 MB)** | **13.8** | **15** | **18** | **68 ms** | **3604** |

The frame time fell 12 per cent and the median frame rate rose by two. The
binary shrank 26 per cent, which is what a working LTO pass looks like: the
same code with the cross-crate calls folded away.

Fifty samples over 342 seconds, no crash.

Build time went from 2.1 to 2.3 minutes on this machine, so the flag is
cheap to adopt.

## What did not help

The frame interval switch is a red herring on this hardware. `README` says
the 30 frames a second were the title's own interval and were lifted, so I
tried to lift it further:

| `VICTORY_FRAME_INTERVAL_US` | fps avg | fps median | frame |
| --- | --- | --- | --- |
| unset (baseline) | 13.1 | 13 | 77 ms |
| 33333 (30 a second) | 5.6 | 7 | 140 ms |
| 20000 (50 a second) | 4.5 | 5 | 366 ms |
| 16667 (60 a second) | 7.1 | 8 | 147 ms |
| 1000 (no wait) | 6.7 | 8 | 176 ms |

Setting the interval makes it strictly worse: it replaces the title's own
pacing with ours and loses whatever the title overlaps against it. **13 fps
here is how fast the layer renders, not a cap.**

## Use it

```
victory-LTO.exe
8.09 MB
sha256 0af6e28a7bfea72a7d9484c55ce2e1c5f9a7cb3487bf4e79ae18ebe0e3ec9a56
```

It carries PR 923 and PR 847 plus the profile change above. Drop it in place
of `victory.exe`; the release `victory.exe.orig` stays beside it.

## Why the number is still not 30

`README` reports 26-30 fps where the fork was developed. This machine differs
in three ways that no switch reaches:

1. **One DIMM.** `Controller1-ChannelA-DIMM0`, 16 GB at 2666 MHz: single
   channel, about 21 GB/s. README asks for 32 GB.
2. **PCIe Gen4 x8.** The card reports `pcie.link.width.max 16` and
   `width.current 8`, so every card-side copy runs at half the link.
3. **8 GB of VRAM.** `TileHeap used 3878Mb / total 3977Mb` while playing.

A frame is 68 ms of which about 32 is copying title memory to the host copy
and 19 is copying shader results back. Both are bus-bound.
