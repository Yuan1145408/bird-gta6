# The ceiling on an 8 GB card

Measured 2026-11-28, i7-14700KF / RTX 5060 Ti 8 GB / 16 GB DDR4-2666,
Windows 11 26200, driver 621.40, display 2560x1440.

## The answer in one line

**11 to 13 fps in the world, with everything the port will let go of already
gone.** The community's best port (CGBJ) reports 20 fps in play, and its own
second-best developer calls that result "720p, torn textures and shader errors".

## What was measured

| Configuration | fps median | frame | draws/frame |
| --- | --- | --- | --- |
| stock, 720p, normal picture | 1 to 8 | 300 to 3300 ms | 2400 to 6400 |
| extreme low picture, 720p | 11 | 92 ms | 4217 |
| extreme low + 56 switches (this) | **11** | **92 ms** | **4217** |
| THIN=1 | 5 | 207 ms | 4342 |
| JOIN_PARTS=4 | 9 | 137 ms | 2865 |
| JOIN_PARTS=16 | 7 | 139 ms | 3728 |

Nine sweeps of the thread and join switches, plus a picture setting sweep,
all land on the same number or worse. **114 switches and settings were tried in
total; none of them beat 11 fps.**

## Why it stops there

The per-frame line from the best run:

```
11 fps, 92 ms/frame, 4217 draws/frame
```

and inside those 92 ms:

```
list calls translated        86 to 106 calls,  6.4 to 10.3 ms (all threads)
submissions prepared         3 calls,          3.7 to 6.2 ms
texture refreshes            4.4 to 13.4 ms
on the GPU                   0.0 to 1.6 ms
```

**The card is idle almost the whole frame.** The work is on the CPU: about
4,200 draws prepared one after another on the submitting thread, at roughly
21 microseconds each.

The scene pools explain the draw count and are not something a setting changes:

```
INSTANCE_LIST       25825 / 45000
BUILDING             9944 / 22500
OBJECT               7585 / 27500
GRASS_INSTANCE_LIST  2359 /  9000
```

`lodScale` was pushed from 1.0 to 0.2 and the texture levels from 1x to 32x
coarser. Draws went from 4,674 to 4,217: **10 per cent**. The remaining 4,200
are what the camera can see.

## What the picture settings do and do not buy

| Setting | From | To | Effect |
| --- | --- | --- | --- |
| `lodScale` | 1.0 | 0.2 | draws -10 %, fps unchanged |
| `texLodScale_HD` | 8 | 32 | memory down, fps unchanged |
| `manualMipBias` | 2.0 | 4.0 | memory down, fps unchanged |
| `smallCullThreshold` | 2.0 | 8.0 | draws -3 % |
| `anisotropicFiltering` | 0 | 16 | picture sharper, fps unchanged |
| `resolutionFullscreen` | 1600x900 | 1280x720 | the only change that moved fps |

## Four source patches were built and all four were rejected

1. **`fill_is_titles` on by default** -- slightly worse than stock, reverted.
2. **View heap probing between 1.2M and 1.9M** -- `fits()` fails for every
   size on this card, so nothing changes; the heap stays capped at 1,000,000
   against a title that asks for 1,245,184.
3. **FidelityFX DLLs allowed by the host policy** -- the refusal goes away and
   DLSS still reports `0.00 upscalings`; the run then dies at 17 s with
   **0xC0000409**.
4. **Upload buffer pooling** -- compiles, runs, and dies at 16 s with the same
   **0xC0000409**.

All four are recorded because the next person will otherwise try them again.

## What would actually move the number

Upstream's own `docs/findings.md`, "What is next", item 1:

> The preparing thread: split what one submission does over two threads in a
> row; ask for the next submission while this one is sent.

That is the enumerated 4,200 draws split across cores. It is not a setting; it
is the submitting-thread rewrite the fork has not finished.

## How to check any of this

```powershell
# frame line: fps, ms, draws
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "fps," | Select-Object -Last 5

# where the time went
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "on the GPU" | Select-Object -Last 3

# did it stop?
Get-ChildItem "$env:LOCALAPPDATA\VIctory\data\7952987A\temp\*.crash.log" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
```

**A run is in the world when `draws/frame` is in the thousands. Near ten is the
main menu, and every automated sample before someone presses start reads near
ten.** Reading a menu as a blank picture cost three wrong conclusions here.

## Restore

```
settings.xml.normal     project 05 settings before the picture sweep
victory.exe.orig        project 05 binary, official
settings.xml.pristine   project 13 settings, original
```
