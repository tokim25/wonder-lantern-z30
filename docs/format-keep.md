# Format protection (format-keep)

Formatting the card in the camera erases the Wonder Lantern files with everything else. With this switched on, the camera reads them into memory first and writes them back before it reports the format as finished. Photos and videos are still erased.

Experimental, OFF by default, not in the `full` preset, not yet tested on a camera.

Menu: extension tab, experimental group, **Format protection**, OFF / ON. The choice is saved in `Z30/WL.CFG` (tag `WLK1`), and that file is one of those written back.

## What it does and does not keep

- Kept: the patch, `WL.CFG` and the other settings files, `LUT01` to `LUT16`, the NP3 colour files, the Linux files, `WL-GLOG.ON`, `WL-LUT.CUBE`, the shutter sounds. The full list is `NAMES` in `features/card/format_keep.py`.
- Not kept: photos, videos, logs, card modules' own files, and `EG209020.BIN` or any other firmware file in the top folder.
- The limit is 8 MB in total. A 17 MB LUT is too large.
- It works only for a format in this camera while Wonder Lantern is running. A computer or another camera erases everything.

If a file that is on the card cannot be kept (too large, no memory, read error), the camera refuses to format and nothing is erased. Switch the item OFF to format anyway.

Do not switch the camera off or open the card door until the camera says the format is finished. From the erase until the files are back, they exist only in memory.

## FAT32 cards

The camera takes only 8.3 names on FAT32 (cards of 32 GB and less). The patch goes back as `WL.PAT`, which the loader also opens. `WL-LOADER.JSON` cannot be read or written there; only the computer tool uses it, not the camera. exFAT cards keep every name.

## How it works

Two hooks, neither with a call inside its window:

| Address (C 1.20) | What happens there |
| --- | --- |
| `0x10362872` | The one routine every format request goes through. The stub reads the files, or answers `0x04370082` (cannot start). |
| `0x103617B6` | Storage task `STOMAIN` (stack 4096 bytes), after the erase and the mount. The stub writes the files back. |

`modules/format_keep/format_keep.c` holds the files in one block of the general memory pool. After the mount it writes each file, reads it back, compares it, and tries once more if it differs. It then writes `Z30/WL-KEEP.LOG` with the counts, the time and the name of any file that failed, and frees the memory.

- If the format fails and the old files are still there, they compare equal and are not written.
- If the card does not mount after the erase, the memory is freed and the files are lost.

## Tests

`python -m unittest tests.test_format_keep` runs the camera's own format, mount and file code on a simulated 32 GB and 64 GB card: two formats in a row, refusals, a card that loses data, OFF equal to stock. The SD driver, timing and the camera's screens are not simulated.

On a camera, with a spare card first:

1. Copy the kit to the spare card, start the camera, switch Format protection ON, and take a photo.
2. Setup menu, Format memory card. Wait for the message.
3. Switch the camera off and on. The extension tab, the settings and the LUTs should be there, and the photo gone.
4. Read `Z30/WL-KEEP.LOG` on a computer: `failed 0`.

Rebuild the payload: `python tools/build_format_keep.py` (arm-none-eabi-gcc 15.3.1).
