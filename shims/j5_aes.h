// P0478T J5 register transfers. The bootloader's SRAM DMA uses a separate path.
// Host and target are little endian. Do not log keys, IVs or block contents.
#include <openssl/evp.h>
#include <stdint.h>

enum { AES_IV_BASE = 0x411a1040, AES_CTRL = 0x411a1050, AES_DATA_BASE = 0x411a1060 };
typedef struct {
    unsigned ctrl, pending, consumed, data[4];
    int active;
    uint64_t remaining;
} J5Aes;

static void aes_pio(J5Aes *s, unsigned addr, unsigned value, int write,
                    unsigned key[4], unsigned iv[4]) {
    if (write && addr == AES_CTRL) {
        *s = (J5Aes){.ctrl = value & ~0x40000003u};
        return;
    }
    if (write && addr == AES_CTRL + 8) {
        s->active = 0;
        s->remaining = (uint64_t)value << 32;
        return;
    }
    if (write && addr == AES_CTRL + 4) {
        s->remaining = (s->remaining & ~UINT64_C(0xffffffff)) | value;
        // CBC, 128-bit key. Bit 2 selects encryption and bit 29 saves context.
        s->active = (s->ctrl & ~0x20000004u) == 0x28 && s->remaining && !(s->remaining % 16);
        if (!s->active) {
            fprintf(stderr, "J5 AES unsupported mode or length (%x, %llu)\n",
                    s->ctrl, (unsigned long long)s->remaining);
            return;
        }
        put(AES_CTRL, s->ctrl | 2);
        return;
    }
    if (!s->active || addr < AES_DATA_BASE || addr >= AES_DATA_BASE + 16 || (addr & 3))
        return;
    unsigned index = (addr - AES_DATA_BASE) / 4;
    if (!write) {
        if (s->pending != 15) return;
        s->consumed |= 1u << index;
        if (s->consumed == 15) {
            s->pending = s->consumed = 0;
            if (!s->remaining) {
                static int reported;
                s->active = 0;
                if (!reported) {
                    fprintf(stderr, "J5 AES register transfer complete\n");
                    reported = 1;
                }
            }
            put(AES_CTRL, s->ctrl | (s->remaining ? 2u : 0u) |
                (!s->remaining && (s->ctrl & 0x20000000) ? 0x40000000u : 0u));
        }
        return;
    }
    if (s->remaining < 16 || s->pending == 15)
        return;
    s->data[index] = value;
    s->pending |= 1u << index;
    if (s->pending != 15) return;
    EVP_CIPHER_CTX *ctx = EVP_CIPHER_CTX_new();
    unsigned output[4];
    int n, encrypt = !!(s->ctrl & 4);
    if (!ctx || !EVP_CipherInit_ex(ctx, EVP_aes_128_cbc(), NULL, (unsigned char *)key,
                                   (unsigned char *)iv, encrypt) ||
        !EVP_CIPHER_CTX_set_padding(ctx, 0) ||
        !EVP_CipherUpdate(ctx, (unsigned char *)output, &n, (unsigned char *)s->data, 16) ||
        n != 16)
        _exit(58);
    EVP_CIPHER_CTX_free(ctx);
    s->remaining -= 16;
    for (unsigned i = 0; i < 4; ++i) {
        iv[i] = encrypt ? output[i] : s->data[i];
        put(AES_DATA_BASE + 4*i, output[i]);
        put(AES_IV_BASE + 4*i, iv[i]);
    }
    put(AES_CTRL, s->ctrl | 1);
}
