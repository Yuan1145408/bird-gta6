# The w24 profile: what finally moved the number

Measured 2026-11-28, i7-14700KF / RTX 5060 Ti 8 GB / 16 GB DDR4-2666,
Windows 11 26200, display 2560x1440.

## Result

| Configuration | fps avg | fps median | fps max | frame | draws |
| --- | --- | --- | --- | --- | --- |
| stock, 720p | 1 to 8 | - | - | 300 to 3300 ms | 2400 to 6400 |
| extreme low picture | 9.5 | 11 | 14 | 92 ms | 4674 |
| + 56 memory switches | 10.3 | 11 | 13 | 92 ms | 4217 |
| **+ w24 (this)** | **12.4** | **13** | **17** | **79 ms** | **3711** |

Stable across a 352 second run with no crash.

## The finding that mattered

`VICTORY_ASYNC_SUBMIT` had never run in any earlier test. It is silently
disabled unless the present is already free:

```rust
// queue/behind.rs
fn started() -> bool {
    if !crate::host::late_free_present() || !super::cuts() {
        tracing::warn!("VICTORY_ASYNC_SUBMIT=1 needs the relay and lists cut at their waits");
        return false;
    }
    ...
}
```

`late_free_present()` needs **`VICTORY_LATE_WAIT=3`**. Every profile before this
one left it at the default, so `ASYNC_SUBMIT=1` was set, accepted, and did
nothing. The log said so once the setting was right:

```
submissions are prepared and sent by a thread of ours, not by the thread that
submits (VICTORY_ASYNC_SUBMIT=1)
submissions prepared by a thread of ours, per frame: 3.0 in 1.0 presents
```

## The second finding

`VICTORY_WIDE_THREADS` is the worker pool used for refreshes, fills, textures
and the merge of what shaders wrote. Its default is `logical_cpus * 3 / 8`
clamped to 2 through 8, so this 28 thread CPU got 8.

Swept:

| WIDE_THREADS | fps median |
| --- | --- |
| 8 (default) | 11 |
| 16 | 5 |
| **24** | **13** |
| 28 | 8 |

24 wins. 28 is worse: the pool then competes with the title's own threads.

## What did not work

| Attempt | Result |
| --- | --- |
| `WIDE_SPIN` 100 / 200 / 500 | slower at every value |
| `SUBMIT_DEPTH` 32 with 16 pipeline workers | never reached the world |
| `lodScale` 0.05 with `smallCullThreshold` 32 | never reached the world |
| `THIN=1` | 5 fps median |
| `JOIN_PARTS` 4 / 16 | 9 / 7 fps median |
| upload buffer pooling patch | 16 s then 0xC0000409 |
| FidelityFX DLLs allowed | 17 s then 0xC0000409 |
| view heap probe to 1.9M | `fits()` fails at every size above 1,000,000 |

`lodScale` below 0.2 makes the title fail to finish loading. The backup for
the working values is `settings.xml.normal`.

## Why 30 fps is out of reach on this card

The frame is still spent on the CPU, not the card:

```
3711 draws / 79 ms = 21 microseconds per draw
on the GPU: 0.0 to 1.6 ms
```

`INSTANCE_LIST` holds 25,825 instances. Even at `lodScale` 0.2 and
`manualMipBias` 4.0, 3,700 draws survive because they are what the camera sees.
The remaining work is the submitting thread enumerating them one at a time --
upstream's own open item, not a setting.

## Use it

The launcher's entry 1 runs this profile:

```
victory.exe play <game>\game_scarlett_master.exe --series-s --dlss performance --fps 30
```

`config/w24-profile.json` holds all 65 switches, the required picture settings
and the launch flags.

## Verify

```powershell
# did the async thread actually start?
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "prepared and sent by a thread" | Select-Object -Last 1

# frame line
Select-String -Path "$env:LOCALAPPDATA\victory\logs\*.log" -Pattern "fps," | Select-Object -Last 5
```
