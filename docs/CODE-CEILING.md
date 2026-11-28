# What code changes cannot buy here

Measured 2026-11-28, i7-14700KF / RTX 5060 Ti 8 GB / 16 GB DDR4-2666.
Every attempt below was built from the fork's own source and run on this
machine. None of them beat the w24 profile, which is 12 fps average, 13
median, 76 ms a frame, over 343 seconds without a stop.

## The frame, as the port reports it

From the best world sample:

```
13.2 fps, 75.8 ms/frame
  (62.8 preparing:
     copies     31.9 ms  36.3 MB
     textures    3.1 ms  19.9 MB;
   0.0 on the GPU;
   18.7 copying back  1.2 MB),
  4543 draws/frame,
  dropped 264 without a host pipeline and 592 indirect
```

Three things stand out: 62.8 of 75.8 ms is preparation, the card is idle
almost the whole frame, and 856 draws a frame are thrown away.

## Attempt 1: parallel the per-list steps

`Host::submit` walks `for list in runs { list.run_deferred(...) }` with a
single `Batch`. Each list writes only into that batch, so the obvious move is
one batch per list, `wide_each` over them, then merge in order.

Written and attempted. The compile fails:

```
error[E0277]: `NonNull<c_void>` cannot be sent between threads safely
```

`Step::Fill(dst, src, len, _)` holds **the title's own raw pointers**.
`wide_each` needs `Send`, and handing the game's addresses to another thread
means the title can free them while that thread is writing. This is a memory
ownership problem, not a code-shape problem. Reverted.

## Attempt 2: make the view heap bigger

Every profile logged:

```
WARN host view heap capped at 1000000; views past it read a null slot count=1245184
```
The port asks for 1,245,184 views against a heap of 1,000,000. A probe was
added to try larger sizes, with the HRESULT logged for each:

```
heap probe: CreateDescriptorHeap refused count=4194304 code=-2147024809
heap probe: CreateDescriptorHeap refused count=2097152 code=-2147024809
heap probe: CreateDescriptorHeap refused count=1900000 code=-2147024809
heap probe: CreateDescriptorHeap refused count=1700000 code=-2147024809
heap probe: CreateDescriptorHeap refused count=1600000 code=-2147024809
heap probe: CreateDescriptorHeap refused count=1400000 code=-2147024809
heap probe: CreateDescriptorHeap refused count=1200000 code=-2147024809
host view heaps hold 1000000 views
```

`-2147024809` is `0x80070057`, `E_INVALIDARG`. **Every size above one million
is refused as an invalid argument, not for want of memory.** `PORTABLE_VIEWS`
in `descriptor/host.rs` is the resource-binding tier 1 and 2 ceiling; this
card is tier 2. The only route past it is bindless, which the fork does not
implement.

Probe removed afterwards.

## Attempt 3: pool the upload buffers

One session logged 9,994 `no upload buffer` warnings, all `E_OUTOFMEMORY`,
mostly 256 KiB. A pool keyed by size class cut that to zero and held it
there. It also ended every run at 16 to 18 seconds with **0xC0000409**
(`STATUS_STACK_BUFFER_OVERRUN`).

## Attempt 4: let the FidelityFX upscaler load

`refused dll="amd_fidelityfx_upscaler_xbox.dll"` explains why DLSS reports
`0.00 upscalings`: the title cannot produce a source size. Adding both
FidelityFX DLLs to `HostPolicy` made the refusal go away and still reported
`0.00 upscalings`, then died at 17 seconds with the same **0xC0000409**.

## Switching sweeps, all worse than w24

| Change | fps avg | fps median | frame |
| --- | --- | --- | --- |
| **w24 (baseline)** | **12.0** | **13** | **76 ms** |
| `WIDE_MERGE=1` | 5.7 | 7 | 153 ms |
| `WIDE_MERGE=1 RELAY=0` | 9.5 | 11 | 102 ms |
| `WIDE_MERGE=1 RELAY=1` | 1.5 | 2 | 1631 ms |
| `RELAY=0` | 5.6 | 6 | 188 ms |
| `CARD_BUFFERS=0` | never reached the world | | |
| `CARD_ROOM_FOR_BUFFERS=0` | 4.6 | 3 | 388 ms |
| `CARD_REHASH_RUNS=1` | 7.8 | 7 | 150 ms |
| `THIN=1` | 7.4 | 5 | 207 ms |
| `JOIN_PARTS=4` | 6.8 | 9 | 137 ms |
| `JOIN_PARTS=16` | 7.7 | 7 | 139 ms |
| `WIDE_THREADS=16` | 6.0 | 5 | 194 ms |
| `WIDE_THREADS=28` | 8.0 | 8 | 128 ms |

## What is left

`cloud/docs/findings.md`, "What is next" item 1:

> The preparing thread: split what one submission does over two threads in a
> row; ask for the next submission while this one is sent.

That is the 4,543 draws enumerated on one core. Doing it needs the title's
raw pointers to be safe across threads, which means the submission model
itself has to change ownership -- the part upstream has not landed.

## Measurement note

Two things skew results here and cost wrong conclusions:

1. **A `draws/frame` near 10 is the main menu.** Automated sampling cannot
   press start, so every unattended run sits there until a person plays.
   Only thousands of draws means the world.
2. **The same profile varies run to run**: w24 measured 13 median once and 12
   the next time from a clean start. Read differences under about 15 per cent
   as noise.
