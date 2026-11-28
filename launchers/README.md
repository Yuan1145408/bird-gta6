# Launchers

One file per job.

## GTA6 launcher (.bat)

The only launcher. Double click it and pick a profile from the menu:

| Choice | Profile | Measured |
| --- | --- | --- |
| 1 | Plan A | 20.8 fps, 56 ms median, no crash in 299 s |
| 2 | Strong | 18.3 fps, 69 ms median |
| 3 | AllFix | 50 switches, upload pool and level trimming |
| 4 | Plan B | 18.3 fps with the render-target reserve at 512 MiB |
| 0 | Stock | no switches at all |

It runs: victory.exe play --series-s --dlss quality --fps 30

In game, **F1** is the settings menu and **F3** the stats panel.

## launcher_paths.txt

One line: the folder that holds victory.exe. The launcher reads it instead
of keeping the path in the batch file, because the folder name contains
characters that a batch line would split on.

Change it if you move the game.

## Notes

- NVIDIA Streamline is found beside the game; no environment variable needs
  to be set by hand.
- Profiles come from victory_env.json in the local install, which holds 38
  measured sets. The four above are the ones worth choosing between.
- Undo everything by closing the window: the switches live only in that process.
