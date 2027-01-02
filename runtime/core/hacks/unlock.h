// Unlock everything (unlock.c): the item ids it owns (unlock_ids.c).
#pragma once
#include <stdint.h>

extern const uint32_t unlock_driver_ids[], unlock_vehicle_ids[], unlock_sticker_ids[];
extern const int unlock_driver_ids_n, unlock_vehicle_ids_n, unlock_sticker_ids_n;
extern const uint32_t unlock_mark_ids[];   // in the sticker table, but not stickers: taken out of a save that has them
extern const int unlock_mark_ids_n;
