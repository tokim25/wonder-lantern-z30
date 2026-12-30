# Early loading of the photo LUT (lut-early-load)

A full photo LUT needs its 64 MiB table in memory. Normally the first photo after power-on, or after choosing another full LUT, reads that table from the card and waits for it. With this option the camera reads it in the background while you are still framing, so that photo finds it ready.

Experimental, card files only, not in the `full` preset, tested in emulation only, not yet on a camera. It has no menu item: a build either has it or not. It needs `photo-lut`, and `af-tracker` or `gyro-evr` (their hook on the accelerometer task calls it).

The picture does not change. The same loader fills the same table, and the photo code reads it as before.

## When it loads

All of this has to be true for 0.6 seconds, and the camera has to have been on for 2.5 seconds:

- photo live view, with no menu, picker or playback over it
- no half-press
- a full LUT is selected and its table is not in memory (the fast LUTs have no table)
- no image was encoded meanwhile

A LUT that fails to load is tried once. It gets another try after a change of LUT or mode. The error message still comes from the photo, as before.

## What stops it

The load looks after every batch, about every 10 ms, whether it should go on.

- A photo stops it and loads the table itself on both cores, as without this option. At worst it waits for one more batch. If the load does not stop within 3 seconds, the photo is saved without the LUT and the usual notice appears.
- Another LUT, OFF, movie mode or standby stops it, and the memory is given back.
- When the camera wants the memory pool empty (a mode change), the load is stopped first and the memory given back at once.

One case works differently from a build without this option. If the camera asks for the pool while a photo is still using the table, the photo now gives the memory back when it is done. Without the option that request is dropped.

## How it is built

`features/photo/photo_lut_preload.py` has the code and the block layout, assembled into the photo LUT core. The task runs on core 2 with priority 29, like the second-core worker of the photo LUT, and sleeps 1 ms after every batch. `ST_BUSY` is 2 while it loads (1 is a photo or a release).

Without the option the patch is the same byte for byte.

`tests/test_photo_lut_early_load.py` runs the photo, the task, the tick and a pool check on four emulated CPUs in random turns, and expands real tables through the early path.

## To check on the camera

1. Power on with a full LUT selected, wait 3 seconds, take a photo. It should save as fast as the second one.
2. Watch the live view in the first 4 seconds after power-on for stutter.
3. Take a photo right after power-on, and right after changing LUT. Both need the LUT in the JPEG.
4. Change to movie and back within the first 4 seconds, several times.
5. Change between two full LUTs quickly, then take a photo.
