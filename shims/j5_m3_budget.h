// P0478T M3s execute Thumb and Thumb-2 from directly mapped DDR after
// reset. Count instructions in a translated block by the first halfword.
// 11101, 11110 and 11111 start 32-bit instructions. Never decode their
// second halfwords as another instruction, even inside an IT block.
#include <stdbool.h>
#include <stdint.h>

enum { J5_M3_BUDGET = 10000 };
static inline unsigned j5_thumb_count(const uint8_t *code, unsigned size) {
    unsigned count = 0;
    for (unsigned i = 1; i < size; count++)
        i += code[i] >= 0xe8 ? 4 : 2;
    return count;
}

// A rejected block runs from its original PC on the next slice. Charge
// a conservative halfword count for unmapped code or unspecified sizes.
static inline bool j5_m3_charge(unsigned *left, const uint8_t *ddr, uint64_t pc, unsigned size) {
    unsigned cost;
    if (!size || size > 4096)
        cost = J5_M3_BUDGET;
    else if (pc >= 0x80000000 && pc <= 0x90000000 - size && !((pc | size) & 1))
        cost = j5_thumb_count(ddr + (pc - 0x80000000), size);
    else
        cost = (size + 1) / 2;
    if (cost > *left)
        return false;
    *left -= cost;
    return true;
}
