/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Format protection (docs/format-keep.md): keep the Wonder Lantern files over a format in the camera.
 *
 * SAVE runs in the task that asks for a format, before stock sees the request: it reads the files into
 * one block of the general memory pool. When a file that is there cannot be kept, it answers REFUSE and
 * the caller returns the stock "cannot start" result, so nothing is erased. RESTORE runs in the storage
 * task, after stock has erased the card and mounted it again: it writes the files, reads each one back
 * and compares it, writes A:\Z30\WL-KEEP.LOG and frees the block. DROP frees it when stock itself
 * refused the request.
 *
 * The first three names of the list are the patch under the names the loader tries, in its order. They are
 * one file, so only the first one found is kept. It goes back as WL.PATCH, or as WL.PAT on a FAT32 card,
 * where the camera takes no longer name: not as WL~1.PAT, which the loader would prefer to a WL.PATCH that
 * a computer writes later.
 *
 * All file calls are messages to the file system task, so any task may make them.
 * Position independent, no writable data: the state is the menu page's block, the names come from
 * features/card/format_keep.py. */
#include <stdint.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef int32_t s32;
typedef uint64_t u64;

#define WORD(a) (*(volatile u32 *)(uintptr_t)(a))
#define POOL_ALLOC ((void *(*)(u32 bytes, u32 pool))0x10211F4Du)
#define POOL_FREE  ((void (*)(void *))0x10211F5Fu)
#define FS_OPEN    ((s32 (*)(const char *path, u32 flags, u32 attr))0x102C89C5u)
#define FS_CLOSE   ((s32 (*)(s32 fd))0x102C89EFu)
#define FS_READ    ((s32 (*)(s32 fd, void *to, u32 n, u32 *done))0x102C8A3Bu)
#define FS_WRITE   ((s32 (*)(s32 fd, const void *from, u32 n, u32 *done))0x102C8A6Bu)
#define FS_SEEK    ((s32 (*)(s32 fd, u32 unused, u64 off, u32 whence, u64 *pos))0x102C8AC7u)
#define FS_REMOVE  ((s32 (*)(const char *path))0x102C8B4Bu)
#define FS_MKDIR   ((s32 (*)(const char *path, u32 attr))0x102C8C27u)
#define CACHE_CLEAN    ((void (*)(const void *, u32))0x10204B0Du)
#define CACHE_CLEAN_INVALIDATE ((void (*)(void *, u32))0x10204B7Du)
#define MS_CLOCK 0xC18EB098u

enum { SAVE, RESTORE, DROP };
enum { PROCEED, REFUSE };
enum { IDLE, SAVING, READY, RESTORING };
enum { READ_ONLY = 0, CREATE = 0x301, ARCHIVE = 0x20, FROM_END = 2 };
enum { LINE = 64, CHUNK = 0x10000, LIMIT = 8 << 20, PATH = 48, LOG = 2048, PATCH_NAMES = 3 };
/* why SAVE refused */
enum { NOTHING_WRONG, STILL_BUSY, TOO_LARGE, NO_MEMORY, READ_FAILED };

struct state {                      /* features/card/format_keep_ui.py */
    u32 mode, fd, unused;
    u32 phase, block, files, bytes;
    u32 reason, restored, failed, ms, formats;
};
_Static_assert(sizeof(struct state) == 48, "features/card/format_keep_ui.py STATE_BYTES");

struct entry { u32 name, index, size, offset; };    /* name: where it is in the list; offset: of the data in the block */
struct block { u32 files, spare[15]; struct entry entry[]; };

#define UP(n) (((n) + LINE - 1u) & ~(u32)(LINE - 1))

static u32 length(const char *s) { u32 n = 0; while (s[n]) n++; return n; }

static void full_path(char *path, const char *name)
{
    u32 i = 0;
    path[0] = 'A'; path[1] = ':'; path[2] = '\\';
    for (; name[i] && i < PATH - 4u; i++) path[3u + i] = name[i];
    path[3u + i] = 0;
}

static s32 size_of(s32 fd, u32 *size)
{
    u64 pos = ~0ull;
    if (!FS_SEEK(fd, 0, 0, FROM_END, &pos) || pos > 0x7FFFFFFFu) return 0;
    *size = (u32)pos;
    pos = ~0ull;
    return FS_SEEK(fd, 0, 0, 0, &pos) != 0 && pos == 0;
}

/* Reads arrive by DMA: whole cache lines, clean before and dropped after, as the card loader does. */
static s32 read_all(s32 fd, u8 *to, u32 n)
{
    while (n) {
        u32 part = n < CHUNK ? n : CHUNK, done = 0;
        CACHE_CLEAN_INVALIDATE(to, UP(part));
        if (FS_READ(fd, to, part, &done) < 0 || done != part) return 0;
        CACHE_CLEAN_INVALIDATE(to, UP(part));
        to += part; n -= part;
    }
    return 1;
}

static s32 write_file(const char *path, const u8 *from, u32 n)
{
    s32 fd = FS_OPEN(path, CREATE, ARCHIVE), ok = 1;
    if (fd < 0) return 0;
    CACHE_CLEAN(from, UP(n));
    while (n && ok) {
        u32 part = n < CHUNK ? n : CHUNK, done = 0;
        ok = FS_WRITE(fd, from, part, &done) == 0 && done == part;
        from += part; n -= part;
    }
    return (FS_CLOSE(fd) == 0) & ok;
}

/* 1 when the file on the card is exactly these bytes */
static s32 same_file(const char *path, const u8 *want, u32 n, u8 *scratch)
{
    u32 size = 0;
    s32 fd = FS_OPEN(path, READ_ONLY, 0);
    if (fd < 0) return 0;
    s32 ok = size_of(fd, &size) && size == n;
    while (n && ok) {
        u32 part = n < CHUNK ? n : CHUNK;
        ok = read_all(fd, scratch, part);
        for (u32 i = 0; ok && i < part; i++) ok = scratch[i] == want[i];
        want += part; n -= part;
    }
    FS_CLOSE(fd);
    return ok;
}

static s32 put_file(const char *path, const u8 *from, u32 n, u8 *scratch)
{
    for (u32 attempt = 0; attempt < 2u; attempt++) {
        if (same_file(path, from, n, scratch)) return 1;     /* also: a format that failed left it there */
        if (attempt) FS_REMOVE(path);
        write_file(path, from, n);
    }
    return same_file(path, from, n, scratch);
}

/* One pass over the list. Without a block: count and add up. With one: read the files into it. */
static u32 collect(const char *names, struct block *b, u32 *files, u32 *bytes, u32 room)
{
    char path[PATH];
    u32 used = 0, count = 0, index = 0;
    for (const char *name = names; *name; name += length(name) + 1u, index++) {
        u32 size = 0, wrong = 0;
        if (count && index < PATCH_NAMES) continue;         /* the patch under another name */
        full_path(path, name);
        s32 fd = FS_OPEN(path, READ_ONLY, 0);
        if (fd < 0) continue;                               /* not on this card */
        if (!size_of(fd, &size)) wrong = READ_FAILED;
        else if (size > LIMIT || used + UP(size) > LIMIT) wrong = TOO_LARGE;
        else if (b) {
            if (count >= *files || UP(size) > room - used) wrong = READ_FAILED;    /* changed meanwhile */
            else {
                struct entry *e = &b->entry[count];
                e->name = (u32)(name - names); e->index = index; e->size = size;
                e->offset = UP((u32)sizeof(*b) + *files * (u32)sizeof(*e)) + CHUNK + used;
                if (!read_all(fd, (u8 *)b + e->offset, size)) wrong = READ_FAILED;
            }
        }
        FS_CLOSE(fd);
        if (wrong) return wrong;
        used += UP(size); count++;
    }
    if (!b) { *files = count; *bytes = used; }
    else if (count != *files) return READ_FAILED;
    else b->files = count;
    return NOTHING_WRONG;
}

static u32 take(struct state *s, u32 from, u32 to)
{
    return __atomic_compare_exchange_n(&s->phase, &from, to, 0, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED);
}

static void let_go(struct state *s)
{
    void *raw = (void *)(uintptr_t)s->block;
    s->block = 0;
    if (raw) POOL_FREE(raw);
    __atomic_store_n(&s->phase, IDLE, __ATOMIC_RELEASE);
}

static struct block *aligned(const struct state *s) { return (struct block *)(uintptr_t)UP(s->block); }

static u32 save(struct state *s, const char *names)
{
    u32 files = 0, bytes = 0, reason;
    if (!take(s, IDLE, SAVING)) { s->reason = STILL_BUSY; return REFUSE; }    /* a format is under way */
    s->files = s->bytes = s->restored = s->failed = 0;
    reason = collect(names, 0, &files, &bytes, 0);
    if (!reason && files) {
        s->block = (u32)(uintptr_t)POOL_ALLOC(UP((u32)sizeof(struct block) + files * (u32)sizeof(struct entry))
                                              + CHUNK + bytes + LINE, 0);
        reason = s->block ? collect(names, aligned(s), &files, &bytes, bytes) : NO_MEMORY;
    }
    s->reason = reason;
    if (reason || !files) { let_go(s); return reason ? REFUSE : PROCEED; }
    s->files = files; s->bytes = bytes;
    __atomic_store_n(&s->phase, READY, __ATOMIC_RELEASE);
    return PROCEED;
}

static char *text(char *to, const char *from) { while (*from) *to++ = *from++; return to; }

static char *number(char *to, u32 v)
{
    char digit[10];
    u32 n = 0;
    do digit[n++] = (char)('0' + v % 10u); while (v /= 10u);
    while (n) *to++ = digit[--n];
    return to;
}

/* The length of a name's folder part, 0 in the top folder. */
static u32 folder_of(const char *name)
{
    u32 cut = 0;
    for (u32 i = 0; name[i]; i++) if (name[i] == '\\') cut = i;
    return cut;
}

/* Make the folders of a name, unless the file before it went into the same one. A folder that is there
 * already answers with an error, which does not matter: the file calls after it tell. */
static void make_folders(char *path, const char *name, const char *before)
{
    u32 cut = folder_of(name), i = 0;
    if (before && folder_of(before) == cut) while (i < cut && name[i] == before[i]) i++;
    if (i == cut) return;
    for (i = 0; i <= cut; i++)
        if (name[i] == '\\') { path[3u + i] = 0; FS_MKDIR(path, 0); path[3u + i] = '\\'; }
}

static void restore(struct state *s, const char *names)
{
    char path[PATH], log[PATH];
    if (!take(s, READY, RESTORING)) return;
    struct block *b = aligned(s);
    u8 *scratch = (u8 *)b + UP((u32)sizeof(*b) + b->files * (u32)sizeof(struct entry));
    const char *before = 0;
    u32 start = WORD(MS_CLOCK);
    for (u32 i = 0; i < b->files; i++) {
        struct entry *e = &b->entry[i];
        const char *name = names + e->name;
        full_path(path, name);
        make_folders(path, name, before);
        before = name;
        u32 patch = e->index < PATCH_NAMES;
        s32 ok = !(patch && e->index) && put_file(path, (const u8 *)b + e->offset, e->size, scratch);
        if (!ok && patch) {
            if (!e->index) FS_REMOVE(path);                  /* no broken patch where the loader looks first */
            *text(path, "A:\\Z30\\WL.PAT") = 0;
            ok = put_file(path, (const u8 *)b + e->offset, e->size, scratch);
        }
        if (ok) { s->restored++; e->offset = 0; }            /* offset 0: done, for the log */
        else s->failed++;
    }
    s->ms = WORD(MS_CLOCK) - start;
    s->formats++;
    char *p = (char *)scratch, *end = p + LOG;
    p = number(text(p, "kept "), s->files);
    p = number(text(p, "\r\nrestored "), s->restored);
    p = number(text(p, "\r\nfailed "), s->failed);
    p = number(text(p, "\r\nms "), s->ms);
    p = text(p, "\r\n");
    for (u32 i = 0; i < b->files && p < end - PATH - 16; i++)
        if (b->entry[i].offset) p = text(text(text(p, "FAILED "), names + b->entry[i].name), "\r\n");
    *text(log, "A:\\Z30\\WL-KEEP.LOG") = 0;
    write_file(log, scratch, (u32)(p - (char *)scratch));
    let_go(s);
}

__attribute__((section(".text.entry"), used))
u32 format_keep(u32 op, struct state *s, const char *names)
{
    if (op == SAVE) return save(s, names);
    if (op == RESTORE) restore(s, names);
    else if (take(s, READY, SAVING)) let_go(s);
    return PROCEED;
}
