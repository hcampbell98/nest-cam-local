/*
 * jffs2put: add files to the root of an unmounted JFFS2 NAND partition without
 * erasing or rewriting any block that contains data.
 *
 * Dropcam Pro (hwver 3) keeps its factory configuration on a JFFS2 mtd9, but the
 * RAM kernel used by the installer has no JFFS2 driver. JFFS2 is log-structured:
 * a file is added by writing inode nodes and a directory entry with a higher
 * version number to unused flash. This helper does only that:
 *
 *   1. Scan every good block. Record the highest inode number, the highest root
 *      directory version, hwver, and which blocks read back as entirely 0xff.
 *   2. Write the file contents to blocks that are entirely 0xff. Read them back.
 *   3. Write all directory entries in a single NAND page. Until that page is
 *      programmed, the camera still sees its original files.
 *
 * Usage: jffs2put check   DEVICE HWVER
 *        jffs2put install DEVICE HWVER DIR NAME:OCTALMODE...
 *
 * Exit status: 0 success, 1 refused or failed before commit (existing files are
 * unaffected), 2 failed while writing the directory entries (state unknown).
 *
 * Freestanding on ARM (raw syscalls, no libc). Define JFFS2PUT_HOSTED to build
 * against libc for tests, and JFFS2PUT_IMAGE to operate on a plain image file.
 */
#include <stdint.h>
#include <stddef.h>

#define O_RDONLY_ 0
#define O_RDWR_   2

#ifdef JFFS2PUT_HOSTED
#include <fcntl.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
static long sys_open(const char *p, int fl) { return open(p, fl); }
static long sys_read(int fd, void *b, size_t n) { return read(fd, b, n); }
static long sys_write(int fd, const void *b, size_t n) { return write(fd, b, n); }
static long sys_lseek(int fd, long o, int w) { return lseek(fd, o, w); }
__attribute__((unused))
static long sys_ioctl(int fd, unsigned long r, void *a) { return ioctl(fd, r, a); }
static void sys_close(int fd) { close(fd); }
#else
static inline long sys3(long nr, long a0, long a1, long a2) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a0;
    register long r1 __asm__("r1") = a1;
    register long r2 __asm__("r2") = a2;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}
static long sys_open(const char *p, int fl) { return sys3(5, (long)p, fl, 0); }
static long sys_read(int fd, void *b, size_t n) { return sys3(3, fd, (long)b, (long)n); }
static long sys_write(int fd, const void *b, size_t n) { return sys3(4, fd, (long)b, (long)n); }
static long sys_lseek(int fd, long o, int w) { return sys3(19, fd, o, w); }
__attribute__((unused))
static long sys_ioctl(int fd, unsigned long r, void *a) { return sys3(54, fd, (long)r, (long)a); }
static void sys_close(int fd) { sys3(6, fd, 0, 0); }
void *memcpy(void *d, const void *s, size_t n) {
    uint8_t *a = d; const uint8_t *b = s;
    while (n--) *a++ = *b++;
    return d;
}
void *memset(void *d, int c, size_t n) {
    uint8_t *a = d;
    while (n--) *a++ = (uint8_t)c;
    return d;
}
#endif

/* ---- MTD user ABI (unchanged between 2.6.38 and current kernels) ---- */
struct mtd_info_u { uint8_t type; uint32_t flags, size, erasesize, writesize, oobsize; uint64_t pad; };
struct erase_u { uint32_t start, length; };
struct ecc_u { uint32_t corrected, failed, badblocks, bbtblocks; };
#define MEMGETINFO     0x80204d01u
#define MEMERASE       0x40084d02u
#define MEMGETBADBLOCK 0x40084d0bu
#define ECCGETSTATS    0x80104d12u
#define MTD_NANDFLASH  4

/* ---- JFFS2 on-flash format (little-endian) ---- */
#define JFFS2_MAGIC   0x1985
#define NT_DIRENT     0xe001
#define NT_INODE      0xe002
#define NT_PADDING    0x2004
#define ROOT_INO      1
#define DT_REG_       8
struct hdr { uint16_t magic, type; uint32_t totlen, hdr_crc; };
struct dirent_n {
    struct hdr h;
    uint32_t pino, version, ino, mctime;
    uint8_t nsize, type, unused[2];
    uint32_t node_crc, name_crc;
};
struct inode_n {
    struct hdr h;
    uint32_t ino, version, mode;
    uint16_t uid, gid;
    uint32_t isize, atime, mtime, ctime, offset, csize, dsize;
    uint8_t compr, usercompr;
    uint16_t flags;
    uint32_t data_crc, node_crc;
};
_Static_assert(sizeof(struct dirent_n) == 40, "dirent layout");
_Static_assert(sizeof(struct inode_n) == 68, "inode layout");

#define MAX_ERASE   (128u * 1024u)
#define MAX_BLOCKS  1024u
#define MAX_FILES   16
#define DATA_CHUNK  4096u    /* JFFS2 data nodes cover at most one page of a file */
#define RESERVE     3u       /* erased blocks left for the camera's own JFFS2 GC */
#define CHECK_NEED  3u       /* blocks a typical installation fills (~340 KB) */
#define FILE_TIME   1700000000u

static uint32_t blk[MAX_ERASE / 4], chk[MAX_ERASE / 4];
static uint8_t  is_free[MAX_BLOCKS];
static uint8_t  chunk[DATA_CHUNK];
static struct mtd_info_u mtd;
static int      dev;
static uint32_t nblocks, nfree, max_ino, root_ver;

static size_t slen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
static int same(const void *a, const void *b, size_t n) {
    const uint8_t *x = a, *y = b;
    while (n--) if (*x++ != *y++) return 0;
    return 1;
}
static void put(const char *s) { long r = sys_write(1, s, slen(s)); (void)r; }
static void putu(uint32_t v) {
    char b[12]; int i = 11;
    b[i] = 0;
    /* ARMv6 has no divide instruction; avoid pulling in libgcc helpers. */
    do {
        uint32_t q = 0, r = 0;
        for (int k = 31; k >= 0; k--) {
            r = (r << 1) | ((v >> k) & 1u);
            if (r >= 10u) { r -= 10u; q |= 1u << k; }
        }
        b[--i] = (char)('0' + r);
        v = q;
    } while (v);
    put(b + i);
}
static int fail(const char *why) { put("jffs2put: "); put(why); put("\n"); return 1; }

/* JFFS2 uses the reflected CRC-32 with a zero seed and no final inversion. */
static uint32_t crc(const void *p, size_t n) {
    const uint8_t *b = p; uint32_t c = 0;
    while (n--) {
        c ^= *b++;
        for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xedb88320u & (0u - (c & 1u)));
    }
    return c;
}

/* ---- Device access ---- */
#ifdef JFFS2PUT_IMAGE
static int dev_info(void) {
    long sz = sys_lseek(dev, 0, 2);
    if (sz <= 0) return -1;
    mtd.type = MTD_NANDFLASH; mtd.size = (uint32_t)sz; mtd.erasesize = MAX_ERASE; mtd.writesize = 2048;
    return 0;
}
static int dev_bad(uint32_t off) { (void)off; return 0; }
static int dev_erase(uint32_t off) {
    memset(chk, 0xff, mtd.erasesize);
    return sys_lseek(dev, (long)off, 0) == (long)off &&
           sys_write(dev, chk, mtd.erasesize) == (long)mtd.erasesize ? 0 : -1;
}
static int dev_ecc(uint32_t *failed) { *failed = 0; return 0; }
#else
static int dev_info(void) { return sys_ioctl(dev, MEMGETINFO, &mtd) < 0 ? -1 : 0; }
static int dev_bad(uint32_t off) { uint64_t o = off; return sys_ioctl(dev, MEMGETBADBLOCK, &o) != 0; }
static int dev_erase(uint32_t off) {
    struct erase_u e = { off, mtd.erasesize };
    return sys_ioctl(dev, MEMERASE, &e) < 0 ? -1 : 0;
}
static int dev_ecc(uint32_t *failed) {
    struct ecc_u e;
    if (sys_ioctl(dev, ECCGETSTATS, &e) < 0) return -1;
    *failed = e.failed;
    return 0;
}
#endif

static int read_full(int fd, void *b, uint32_t n) {
    uint8_t *p = b;
    while (n) {
        long r = sys_read(fd, p, n);
        if (r <= 0) return -1;
        p += r; n -= (uint32_t)r;
    }
    return 0;
}
static int dev_read(uint32_t off, void *b, uint32_t n) {
    return sys_lseek(dev, (long)off, 0) == (long)off ? read_full(dev, b, n) : -1;
}

/* Return the next valid node at or after *pos within the loaded block. */
static const struct hdr *next_node(uint32_t *pos) {
    while (*pos + sizeof(struct hdr) <= mtd.erasesize) {
        const struct hdr *h = (const struct hdr *)((const uint8_t *)blk + *pos);
        if (h->magic == JFFS2_MAGIC && h->totlen >= sizeof(*h) &&
            h->totlen <= mtd.erasesize - *pos && crc(h, 8) == h->hdr_crc) {
            *pos += (h->totlen + 3u) & ~3u;
            return h;
        }
        *pos += 4;
    }
    return NULL;
}
static const struct dirent_n *as_dirent(const struct hdr *h) {
    const struct dirent_n *d = (const struct dirent_n *)h;
    if (h->type != NT_DIRENT || h->totlen < sizeof(*d) || crc(d, sizeof(*d) - 8) != d->node_crc ||
        d->nsize > h->totlen - sizeof(*d) || crc(d + 1, d->nsize) != d->name_crc) return NULL;
    return d;
}
static const struct inode_n *as_inode(const struct hdr *h) {
    const struct inode_n *n = (const struct inode_n *)h;
    if (h->type != NT_INODE || h->totlen < sizeof(*n) || crc(n, sizeof(*n) - 8) != n->node_crc) return NULL;
    return n;
}

static int scan(char hwver) {
    uint32_t hw_ino = 0, hw_dver = 0, hw_iver = 0, nodes = 0, bad = 0, ecc0, ecc1;
    int hw_val = -1;

    if (dev_info() < 0) return fail("cannot read partition geometry");
    if (mtd.type != MTD_NANDFLASH || !mtd.erasesize || mtd.erasesize > MAX_ERASE ||
        (mtd.erasesize & (mtd.erasesize - 1)) || mtd.writesize < 512 || mtd.writesize > 4096 ||
        (mtd.writesize & (mtd.writesize - 1)) || (mtd.size & (mtd.erasesize - 1)))
        return fail("unexpected flash geometry");
    nblocks = 0;
    for (uint32_t o = 0; o < mtd.size; o += mtd.erasesize) nblocks++;
    if (nblocks < 8 || nblocks > MAX_BLOCKS) return fail("unexpected partition size");
    if (dev_ecc(&ecc0) < 0) return fail("cannot read ECC statistics");

    /* Two passes: the hwver inode can be stored before its directory entry. */
    for (int pass = 0; pass < 2; pass++) {
        for (uint32_t b = 0; b < nblocks; b++) {
            uint32_t off = b * mtd.erasesize, pos = 0, i;
            const struct hdr *h;
            if (dev_bad(off)) { if (!pass) bad++; continue; }
            if (dev_read(off, blk, mtd.erasesize) < 0) return fail("flash read failed");
            for (i = 0; i < mtd.erasesize / 4 && blk[i] == 0xffffffffu; i++) ;
            if (i == mtd.erasesize / 4) { if (!pass) { is_free[b] = 1; nfree++; } continue; }
            while ((h = next_node(&pos))) {
                const struct dirent_n *d = as_dirent(h);
                const struct inode_n *n = as_inode(h);
                if (!pass) {
                    nodes++;
                    if (d) {
                        if (d->ino > max_ino) max_ino = d->ino;
                        if (d->pino > max_ino) max_ino = d->pino;
                        if (d->pino == ROOT_INO) {
                            if (d->version > root_ver) root_ver = d->version;
                            if (d->nsize == 5 && same(d + 1, "hwver", 5) && d->version >= hw_dver) {
                                hw_dver = d->version;
                                hw_ino = d->ino;   /* 0 means deleted */
                            }
                        }
                    }
                    if (n) {
                        if (n->ino > max_ino) max_ino = n->ino;
                        if (n->ino == ROOT_INO && n->version > root_ver) root_ver = n->version;
                    }
                } else if (n && n->ino == hw_ino && n->dsize && n->version >= hw_iver) {
                    const uint8_t *t = (const uint8_t *)(n + 1);
                    hw_iver = n->version;
                    hw_val = -1;
                    if (n->compr == 0 && n->offset == 0 && n->csize == n->dsize && n->isize == n->dsize &&
                        n->csize <= h->totlen - sizeof(*n) && crc(t, n->csize) == n->data_crc) {
                        uint32_t k = 1;
                        while (k < n->csize && (t[k] == '\n' || t[k] == '\r' || t[k] == ' ')) k++;
                        if (k == n->csize) hw_val = t[0];
                    }
                }
            }
        }
        if (!pass && !nodes) return fail("no JFFS2 data found on this partition");
        if (!pass && !hw_ino) return fail("no hwver file found; refusing to modify an unknown volume");
    }
    if (dev_ecc(&ecc1) < 0 || ecc1 != ecc0) return fail("uncorrectable flash errors while reading; refusing to write");

    put("jffs2put: blocks="); putu(nblocks); put(" empty="); putu(nfree); put(" bad="); putu(bad);
    put(" nodes="); putu(nodes); put(" hwver=");
    if (hw_val < 0) { put("unreadable\n"); return 1; }
    { char c[3] = { (char)hw_val, '\n', 0 }; put(c); }
    if (hw_val != hwver) return fail("hwver does not match the expected camera");
    if (max_ino > 0xfffffff0u - MAX_FILES || root_ver > 0xfffffff0u - MAX_FILES)
        return fail("inode or version numbers exhausted");
    return 0;
}

/* ---- Log writer: fills erased blocks from low to high addresses ---- */
static uint32_t w_block, w_pos, w_done;
static int w_open;

/* Pad to a page boundary the same way the kernel does, then program and verify. */
static int flush(void) {
    uint32_t end = (w_pos + mtd.writesize - 1) & ~(mtd.writesize - 1);
    uint32_t off = w_block * mtd.erasesize + w_done, len = end - w_done, gap = end - w_pos;
    uint8_t *p = (uint8_t *)blk + w_pos;
    if (!w_open || !len) return 0;
    memset(p, 0, gap);
    if (gap >= sizeof(struct hdr)) {
        struct hdr h = { JFFS2_MAGIC, NT_PADDING, gap, 0 };
        h.hdr_crc = crc(&h, 8);
        memcpy(p, &h, sizeof(h));
    }
    for (uint32_t i = 0; i < len; i += mtd.writesize) {
        if (sys_lseek(dev, (long)(off + i), 0) != (long)(off + i) ||
            sys_write(dev, (uint8_t *)blk + w_done + i, mtd.writesize) != (long)mtd.writesize)
            return -1;
    }
    if (dev_read(off, chk, len) < 0 || !same(chk, (uint8_t *)blk + w_done, len)) return -1;
    w_pos = w_done = end;
    return 0;
}
static int next_block(void) {
    uint32_t b = w_open ? w_block + 1 : 0;
    if (flush() < 0) return -1;
    while (b < nblocks && !is_free[b]) b++;
    if (b == nblocks) return -1;
    /* This block was verified to be all 0xff. Erase it again so that a page
     * programmed with 0xff by an earlier tool is never programmed twice. */
    if (dev_erase(b * mtd.erasesize) < 0) return -1;
    w_block = b; w_pos = w_done = 0; w_open = 1;
    return 0;
}
static int append(const void *node, uint32_t nlen, const void *data, uint32_t dlen) {
    uint32_t tot = (nlen + dlen + 3u) & ~3u;
    if (!w_open || w_pos + tot > mtd.erasesize)
        if (next_block() < 0) return -1;
    uint8_t *p = (uint8_t *)blk + w_pos;
    memcpy(p, node, nlen);
    memcpy(p + nlen, data, dlen);
    memset(p + nlen + dlen, 0, tot - nlen - dlen);
    w_pos += tot;
    return 0;
}

static struct { const char *name; uint32_t nlen, mode; int fd; uint32_t size; } files[MAX_FILES];

static int install(const char *dir, int n, char **spec) {
    static char path[256];
    uint32_t bytes = 0, need, dirbytes = 0;
    size_t dl = slen(dir);
    if (n < 1 || n > MAX_FILES) return fail("bad file count");
    for (int i = 0; i < n; i++) {
        const char *s = spec[i]; uint32_t k = 0, m = 0;
        while (s[k] && s[k] != ':') k++;
        if (!k || k > 64 || s[k] != ':' || dl + k + 2 > sizeof(path)) return fail("bad file argument");
        for (const char *q = s + k + 1; *q; q++) {
            if (*q < '0' || *q > '7') return fail("bad file mode");
            m = m * 8 + (uint32_t)(*q - '0');
        }
        memcpy(path, dir, dl); path[dl] = '/'; memcpy(path + dl + 1, s, k); path[dl + 1 + k] = 0;
        files[i].fd = (int)sys_open(path, O_RDONLY_);
        long sz = files[i].fd < 0 ? -1 : sys_lseek(files[i].fd, 0, 2);
        if (sz <= 0 || sz > (long)mtd.size || sys_lseek(files[i].fd, 0, 0) != 0) return fail("cannot read payload file");
        files[i].name = s; files[i].nlen = k; files[i].mode = 0100000u | (m & 07777u); files[i].size = (uint32_t)sz;
        for (uint32_t o = 0; o < (uint32_t)sz; o += DATA_CHUNK) bytes += sizeof(struct inode_n) + 4;
        bytes += (uint32_t)sz;
        dirbytes += (sizeof(struct dirent_n) + k + 3u) & ~3u;
    }
    if (dirbytes > mtd.writesize) return fail("too many files for one directory page");
    /* Each block can waste less than one maximum-size node at its end. Allow two
     * extra pages for padding before the directory page and the page itself. */
    need = 0;
    for (uint32_t cap = 0; cap < bytes + 2 * mtd.writesize; cap += mtd.erasesize - DATA_CHUNK - sizeof(struct inode_n)) need++;
    put("jffs2put: need="); putu(need); put(" reserve="); putu(RESERVE); put("\n");
    if (nfree < need + RESERVE) return fail("not enough empty flash blocks");

    for (int i = 0; i < n; i++) {
        uint32_t ver = 0;
        for (uint32_t o = 0; o < files[i].size; ) {
            uint32_t len = files[i].size - o;
            if (len > DATA_CHUNK) len = DATA_CHUNK;
            if (read_full(files[i].fd, chunk, len) < 0) return fail("payload read failed; existing files are unchanged");
            struct inode_n r;
            memset(&r, 0, sizeof(r));
            r.h.magic = JFFS2_MAGIC; r.h.type = NT_INODE; r.h.totlen = sizeof(r) + len; r.h.hdr_crc = crc(&r, 8);
            r.ino = max_ino + 1 + (uint32_t)i; r.version = ++ver; r.mode = files[i].mode;
            r.isize = files[i].size; r.atime = r.mtime = r.ctime = FILE_TIME;
            r.offset = o; r.csize = r.dsize = len;
            r.data_crc = crc(chunk, len); r.node_crc = crc(&r, sizeof(r) - 8);
            if (append(&r, sizeof(r), chunk, len) < 0) return fail("flash write failed; existing files are unchanged");
            o += len;
        }
        sys_close(files[i].fd);
    }
    if (flush() < 0) return fail("flash verify failed; existing files are unchanged");

    /* Commit: every directory entry goes into one freshly started page. */
    if (w_pos + mtd.writesize > mtd.erasesize && next_block() < 0)
        return fail("flash write failed; existing files are unchanged");
    for (int i = 0; i < n; i++) {
        struct dirent_n d;
        memset(&d, 0, sizeof(d));
        d.h.magic = JFFS2_MAGIC; d.h.type = NT_DIRENT; d.h.totlen = sizeof(d) + files[i].nlen; d.h.hdr_crc = crc(&d, 8);
        d.pino = ROOT_INO; d.version = root_ver + 1 + (uint32_t)i; d.ino = max_ino + 1 + (uint32_t)i;
        d.mctime = FILE_TIME; d.nsize = (uint8_t)files[i].nlen; d.type = DT_REG_;
        d.node_crc = crc(&d, sizeof(d) - 8); d.name_crc = crc(files[i].name, files[i].nlen);
        if (append(&d, sizeof(d), files[i].name, files[i].nlen) < 0) return 2;
    }
    if (flush() < 0) { fail("directory page verify failed; flash state unknown"); return 2; }
    put("jffs2put: installed "); putu((uint32_t)n); put(" files; no block containing data was erased\n");
    return 0;
}

static int run(int argc, char **argv) {
    int rc, ins;
    if (argc < 4 || slen(argv[3]) != 1) return fail("usage: check|install DEVICE HWVER [DIR NAME:MODE...]");
    ins = same(argv[1], "install", 8);
    if (!ins && !same(argv[1], "check", 6)) return fail("unknown command");
    if (ins && argc < 6) return fail("missing files");
    dev = (int)sys_open(argv[2], ins ? O_RDWR_ : O_RDONLY_);
    if (dev < 0) return fail("cannot open device");
    rc = scan(argv[3][0]);
    if (!rc && ins) rc = install(argv[4], argc - 5, argv + 5);
    if (!rc && !ins && nfree < RESERVE + CHECK_NEED) rc = fail("not enough empty flash blocks for an installation");
    sys_close(dev);
    return rc;
}

#ifdef JFFS2PUT_HOSTED
int main(int argc, char **argv) { return run(argc, argv); }
#else
__attribute__((used)) void start_c(long *sp) { sys3(1, run((int)sp[0], (char **)(sp + 1)), 0, 0); }
__asm__(".global _start\n_start:\n mov r0, sp\n bic sp, sp, #7\n bl start_c\n");
#endif
