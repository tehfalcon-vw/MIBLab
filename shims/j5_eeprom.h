// M30 McSPI at 481a4000, channel 2. Only complete transactions commit.
#include <stdint.h>
#include <string.h>
typedef struct {
    uint8_t *data, command, enabled, selected;
    uint16_t address;
    unsigned count, reads, writes;
    uint8_t pending[65536];
} PqEeprom;

static void eeprom_select(PqEeprom *e, unsigned on) {
    if (on && !e->selected) {
        e->count = 0;
        e->address = 0;
    } else if (!on && e->selected) {
        if (e->count == 1 && e->command == 6)
            e->enabled = 1;
        if (e->count == 1 && e->command == 4)
            e->enabled = 0;
        if (e->command == 2 && e->enabled && e->count > 3) {
            unsigned n = e->count - 3;
            if (n <= 65536u - e->address) {
                memcpy(e->data + e->address, e->pending, n);
                e->writes++;
            }
            e->enabled = 0;
        }
    }
    e->selected = !!on;
}

static uint8_t eeprom_transfer(PqEeprom *e, uint8_t tx) {
    if (!e->selected)
        return 0xff;
    unsigned i = e->count++;
    if (!i)
        e->command = tx;
    else if (e->command == 5)
        return e->enabled << 1;
    else if (i < 3)
        e->address = (e->address << 8) | tx;
    else if (e->command == 3) {
        e->reads++;
        return e->data[e->address++];
    } else if (e->command == 2 && i - 3 < sizeof e->pending)
        e->pending[i - 3] = tx;
    return 0xff;
}
