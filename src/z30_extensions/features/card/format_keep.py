# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Format protection (docs/format-keep.md): the Wonder Lantern files survive a format in the camera.

0x10362872(slot, option, callback) is the only place that asks for a format: the Setup menu, the PC
connection and the phone service all come through it. Its first 10 bytes hold no call, so they move
into a stub that first lets modules/format_keep read the files into memory. When a file that is on
the card cannot be kept, the stub answers with the stock "cannot start" result and nothing is erased.

The storage task erases the card (0x102A3F1E) and mounts it again (0x103615CC). Right after that, at
0x103617B6, it combines the two results; the second stub does the same after it has written the files
back. That is still inside the format, so the camera reports the format as finished only when the files
are on the card. The window holds no call: the patch may load while the storage task is waiting in one.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu.layout import SUCCESS
from .format_keep_payload import CODE, SHA256, SIZE

REQUEST = 0x10362872
REQUEST_STOCK = bytes.fromhex('f0b5' '87b0' '1546' '0e46' '0746')   # push; sub sp; mov r5,r2; mov r6,r1; mov r7,r0
MOUNTED = 0x103617B6
MOUNTED_STOCK = bytes.fromhex('a845' '4046' '02d0' 'ac42' '00d1')   # cmp r8,r5; mov r0,r8; beq; cmp r4,r5; bne
COMBINED = 0x103617C2          # where both branches go; the instruction between them is mov r4,r0
CANNOT_START = 0x04370082      # what 0x10362872 answers when there is no card
SAVE, RESTORE, DROP = range(3)
OFF, ON = range(2)

# What the camera opens by name, below A:\\. First the patch under the three names the loader tries, in
# its order (features/card/loader.py); modules/format_keep/format_keep.c relies on that.
PATCHES = ('Z30\\WL.PATCH', 'Z30\\WL~1.PAT', 'Z30\\WL.PAT')
Z30_FILES = ('Z30\\WL-LOADER.JSON', 'Z30\\WL.CFG', 'Z30\\WL.DEV', 'Z30\\WL.SKIP')
LUTS = (*(f'Z30\\LUT\\LUT{i:02d}.YF4' for i in range(1, 17)), *(f'Z30\\LUT\\LUT{i}.YF4' for i in range(1, 10)))
COLOURS = (*(f'Z30\\NP3\\B{i:02d}.YF4' for i in range(1, 17)),
           *(f'Z30\\NP3\\{kind}{i}.YF4' for kind in 'BC' for i in range(1, 10)))
LINUX = tuple(f'Z30\\LINUX\\{name}' for name in ('ZIMAGE', 'Z30.DTB', 'AUTORUN.SH', 'WIFI.CONF'))
# Settings files: these two are current, the others are read once when WL.CFG has no record yet.
SETTINGS = ('WL.CFG', *(f'WL-{name}.CFG' for name in (
    'FOCUS', 'GYROZ', '3DTRK', 'AARM', 'AFCOL', 'AFTRK', 'ASPECT', 'FILM', 'FNKEY', 'GYRO', 'IMENU', 'ISODBL',
    'JUMP', 'KEEP', 'LEVEL', 'LIVE', 'NEF', 'NETPR', 'NP3', 'PLUT', 'PRECAP', 'RED', 'SHLD', 'SKIN', 'SOFT',
    'SOUND', 'STAMP', 'TRKR', 'VIDEO', 'VUI', 'WIFI', 'ZEBRA')))
OTHER = ('WL-GLOG.ON', 'WL-LUT.CUBE', 'SHUTTER.WAV', *(f'SHUTTER\\{i}.WAV' for i in range(1, 5)))
NAMES = (*PATCHES, *Z30_FILES, *LUTS, *COLOURS, *LINUX, *SETTINGS, *OTHER)
MAX_NAME = 44                  # PATH in modules/format_keep.c, less "A:\\" and the end


def add(plan):
    """After the framework: the stubs ask the menu page whether it is ON."""
    code = bytes(CODE)
    if len(code) != SIZE or len(code) % 4:
        raise ValueError('Format protection payload is truncated')
    if len(set(NAMES)) != len(NAMES) or max(map(len, NAMES)) > MAX_NAME:
        raise ValueError('Format protection: a file name is there twice or too long')
    names = plan.alloc(b''.join(name.encode('ascii') + b'\0' for name in NAMES) + b'\0')
    plan.alloc(bytes(-plan.address % 8))
    payload = plan.alloc(code)
    run = lambda op: f"movs r0, #{op}; {c('r2', names)} {n(payload)}"

    request = plan.alloc(bytes(192))
    plan.put(request, assemble(f'''
        push {{r4-r8, lr}}; mov r4, r0; mov r5, r1; mov r6, r2; movs r7, #0;
        cmp r4, #0; bne go; cmp r6, #0; beq go;
        {n(plan.keep_choice)} cmp r0, #{ON}; bne go;
        {n(plan.keep_get)} cmp r0, #0; beq go;
        mov r7, r0; mov r1, r7; {run(SAVE)} cmp r0, #0; bne refuse;
        go: mov r0, r4; mov r1, r5; mov r2, r6; bl stock;
        cmp r7, #0; beq done; {c('r1', SUCCESS)} cmp r0, r1; beq done;
        mov r4, r0; mov r1, r7; {run(DROP)} mov r0, r4; b done;
        refuse: {c('r0', CANNOT_START)}
        done: pop {{r4-r8, pc}};
        stock: push {{r4-r7, lr}}; sub sp, #0x1c; mov r5, r2; mov r6, r1; mov r7, r0;
        {c('r12', (REQUEST + len(REQUEST_STOCK)) | 1)} bx r12;
    ''', request, 192))
    plan.edit(REQUEST, jump(REQUEST, request, len(REQUEST_STOCK)), 'Format protection: read the files', REQUEST_STOCK)

    # r4 the format result, r5 SUCCESS, r6 the slot, r8 the mount result.
    mounted = plan.alloc(bytes(96))
    plan.put(mounted, assemble(f'''
        cmp r6, #0; bne combine;
        {n(plan.keep_get)} cmp r0, #0; beq combine; mov r1, r0;
        cmp r8, r5; bne drop; {run(RESTORE)} b combine;
        drop: {run(DROP)}
        combine: cmp r8, r5; beq out; cmp r4, r5; bne out; mov r4, r8;
        out: {c('r12', COMBINED | 1)} bx r12;
    ''', mounted, 96))
    plan.edit(MOUNTED, jump(MOUNTED, mounted, len(MOUNTED_STOCK)), 'Format protection: write the files back', MOUNTED_STOCK)
    plan.features['format_keep'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE, source='modules/format_keep/format_keep.c',
        sites=[hex(REQUEST), hex(MOUNTED)], stubs=[hex(request), hex(mounted)], payload=hex(payload),
        names=len(NAMES), log='Z30/WL-KEEP.LOG', camera_verified=False)
