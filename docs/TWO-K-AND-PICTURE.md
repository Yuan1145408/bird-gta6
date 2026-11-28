# The 2K question, measured

Tested 2026-11-28 on i7-14700KF / RTX 5060 Ti 8 GB / 16 GB DDR4-2666,
Windows 11 26200, driver 621.40, display 2560x1440.

## What was asked

30 fps at about 2K, a picture as close to the PS5 version as this port allows.

## What the picture was made of

The title's settings file was the first thing wrong. Before any change:

| Setting | Was | Meaning |
| --- | --- | --- |
| `resolutionFullscreen` | 1600x900 | output scaled up to the 2560x1440 display |
| `anisotropicFiltering` | 0 | distant textures shimmer and smear |
| `manualMipBias` | 2.0 | every texture sampled two levels coarser |
| `sharpenEnabled` | false | nothing counters upscaling softness |
| `sharpenIntensity` | 0.0 | |
| `directionalScreenSpaceShadowQuality` | 0.0 | no screen-space shadows |
| `worldHeightShadowQuality` | 0.0 | no height shadows |

That list alone explains blur, shimmer, a washed-out picture and missing shadows.

Five of those are cheap to undo and were undone:

```
resolutionFullscreen          1600x900 -> 2560x1440   (no output scaling)
anisotropicFiltering          0 -> 16                 (texture sharpness)
manualMipBias                 2.0 -> 0                (no forced coarse mip)
sharpenEnabled                false -> true
sharpenIntensity              0.0 -> 0.3
desiredFPS / frameRateLimit   60 -> 30
```

Shadows were left off on purpose: they cost frames this card does not have to
spare, and they are one switch away in F1.

## Why 2K cannot be certified here

Two hard walls, both from the log rather than from guesswork.

### Wall 1: the view heap

```
WARN host view heap capped at 1000000;
     views past it read a null slot count=1245184
INFO host view heaps hold 1000000 views
```

The title asks for 1,245,184 views. The port caps the heap at 1,000,000 because
that is what `PORTABLE_VIEWS` allows on NVIDIA hardware. A source patch that
probes larger sizes reports that **nothing between 1,200,000 and 1,900,000 fits
on this card** -- `fits()` simply fails. About 245,000 views therefore read the
null slot.

### Wall 2: the upscaler never runs

```
WARN victory_hle::modules::kernel: a host DLL outside the host policy:
     refused dll="amd_fidelityfx_upscaler_xbox.dll"
WARN streamline: DLSSContext 'getOptimalSettings' returns invalid size (0 x 0)
INFO victory_gpu::streamline: DLSS per frame: 0.00 upscalings by DLSS
```

The title's FidelityFX upscaler is refused by the host policy, so it cannot
produce a source size, so DLSS reports `0.00 upscalings` and no upscaling
happens at all.

Adding the two FidelityFX DLLs to `HostPolicy::default()` in
`crates/victory-hle/src/host.rs` makes the refusal go away (`refused
fidelityfx: 0`), but the run then dies at 17 seconds with **0xC0000409**
(`STATUS_STACK_BUFFER_OVERRUN`). Loading AMD's upscaler into an NVIDIA title
process is not a supported path in this fork.

**Not adopted.** Recorded here so the next person does not repeat it.

## A measurement trap worth writing down

Automated sampling cannot reach gameplay in this port: the title waits at the
main menu with 8 to 10 draws a frame until someone presses start. Every entry
below was taken by polling the window title.

| Mode | draws/frame at the menu | In the world |
| --- | --- | --- |
| `--series-s` | 8 to 10 | 2,530 |
| `--res 1080to1440` | 9 to 10 | not sampled |
| `--res 1440` | 9 to 10 | not sampled |

So a `draws` count near 10 is the **menu**, not a broken picture. Three wrong
conclusions were drawn from that before it was noticed.

## Ranked options

| Priority | Change | Expected | Risk |
| --- | --- | --- | --- |
| 1 | The five settings above plus native 2560x1440 | sharper picture, no output scaling, 30 fps cap honoured | none: `settings.xml.pristine` restores it |
| 2 | `--series-s` when frames matter more than pixels | 2,530 draws in the world, ~20 fps measured | softer picture |
| 3 | Turn shadows on in F1 | matches the PS5 look | costs frames this card does not have |
| 4 | Source patch: split the preparing thread | the only route to a higher frame rate | large; upstream has not finished it either |

## How to check it

```powershell
# Is the upscaler running at all?
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "DLSS per frame" | Select-Object -Last 1

# Is the view heap still capped?
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "view heap" | Select-Object -Last 2

# Where the frame goes
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "ms/frame" | Select-Object -Last 5
```

A run is in the world when `draws/frame` is in the thousands. Near ten is a menu.

## Restore

```
settings.xml.pristine   the settings file as it was found
victory.exe.orig        project 13's own binary, before any experiment
```
