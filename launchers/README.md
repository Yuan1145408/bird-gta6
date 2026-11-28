# Launchers

One file. Double click it and pick from the menu.

## GTA6 launcher (.bat)

| Choice | What it runs |
| --- | --- |
| 1 | project 13 at 2560x1440, AF 16, sharpen 0.3 |
| 2 | project 13 at Series S 720p |
| 3 | project 05 at 2560x1440 |
| 4 | project 05 at Series S 720p, the 20.8 fps configuration |

Every entry runs:

```
victory.exe play <game folder>\game_scarlett_master.exe --res ... --dlss quality --fps 30
```

In game, **F1** is the settings menu and **F3** the stats panel.

## launcher_paths.txt

`PROJ_1` to `PROJ_4`, one folder each. The launcher reads them instead of keeping
paths in the batch file, because the game folder's name would split a batch line.

## Which to pick

- Frames matter more: **4**. That configuration measured 20.8 fps average,
  56 ms median frame and no crash in 299 seconds.
- Pixels matter more: **1**. It honours 2560x1440 and turns anisotropic filtering
  and sharpening back on. See `docs/TWO-K-AND-PICTURE.md` for what the port
  cannot do at that size on an 8 GB card.

## Restore

Closing the window undoes every switch: they live only in that process.
For the picture settings, copy `settings.xml.pristine` back over `settings.xml`
in the project's `data\7952987A\storage\settings` folder.
