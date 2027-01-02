// What memory.c shares with memory_early.c (MKW_EARLY_READ): the trap map and its lock. Not for other files.
#ifndef MEMORY_INT_H
#define MEMORY_INT_H
#include <stdint.h>

#include "platform/platform.h"

extern PlatMutex frz_lock;
extern uint8_t *trapped;                  // per guest page: 1 a read trap (memory.c), 2 an early-read watch, 3 a base
                                          // trap (memory_btrap.c), 4 a spilled page (memory_spill.c),
                                          // 5 a page waited for when touched (memory_read.c)
extern int64_t mem_early_pages;           // frz_lock: pages watched now
int watched(uint64_t addr, uint64_t size);
// Page marks (memory_marks.c, MKW_PAGE_MARKS)
int mem_marks_init(void);     // the table at RT_MARKS_BASE; 0 when its addresses are taken
void mem_marks_config(void);  // reads MKW_PAGE_MARKS (after cfg_init)
void mem_marks_dropped(uint64_t addr, uint64_t n);   // check mode: pages the game gave back
uint64_t mem_marks_written(uint64_t addr, uint64_t size, uint64_t *pages, uint64_t max, int reset);   // plat_mem_written's
int mem_trap_init(void);                  // the trap map; 0 when traps are unavailable (Windows)
int mem_watch_init(void);                 // the map for early-read watches (trapped 2) only: also on Windows
uint64_t mem_early_release_locked(uint64_t a, int access);   // the fence to wait for once unlocked, 0 none
void mem_thaw_regions_locked(uint64_t a, uint64_t n);   // frz_lock held: no region over [a, a+n) stays frozen
void mem_early_release_run_locked(uint64_t p, uint64_t n);   // frz_lock held: n watched pages from p, without a wait
void mem_base_fill_run_locked(uint64_t p, uint64_t n);       // frz_lock held: mem_base_fill_locked of n pages from p
void mem_base_fill_locked(uint64_t p);   // frz_lock held: a base-trapped page copied to its base, then writable
void mem_spill_fill_locked(uint64_t p, int why);   // frz_lock held: a spilled page (and the next ones) back from the
                                                   // file, read-write; why 1: an access, 2: a thaw
void mem_early_filled_locked(uint64_t a, int access);   // a trapped page was filled from the live shadow
#define EW_FROZEN 0xf   // a watched page's kept protection: read-write, or read-only by a write-watch freeze (the release
                        // asks the region)
int mem_early_prot_locked(uint64_t p);                 // the protection kept under page p's early watch, as it is stored
void mem_untrap_locked(uint64_t a, uint64_t n);        // frz_lock held: no trap of any kind stays over [a, a+n)
int mem_settling_locked(uint64_t p, int hard);         // memory_settle.c, frz_lock held: no watch goes on p now; hard 1:
                                                       // whether nothing may change its protection
// memory_read.c
extern int64_t mem_read_pages;                         // frz_lock: pages shut now
int mem_read_under_locked(uint64_t p);                 // an early watch goes under page p's: its kept protection
int mem_own_locked(uint64_t p);                        // an untrapped page's protection to go back to, -1 for a hole
void mem_own_changed_locked(uint64_t a, uint64_t n);   // the map changes there
void mem_read_release_locked(uint64_t p);              // page p opened without its bytes
void mem_read_fault(uint64_t a);                       // a touch of a shut page, which is retried after
void mem_read_copy_out(void *dst, uint64_t a, uint64_t n);
// memory_early.c's state its diagnosis reads (memory_early_diag.c)
extern uint64_t *mem_lastf, *mem_prevf;                         // per page: the newest submit listed writing it, the one before
extern uint64_t (*mem_fence_done)(void), (*mem_fence_queued)(void);
extern uint64_t mem_early_frame;                                // the frame mem_early_log saw last
void mem_early_ev_note(int kind, uint64_t addr, uint64_t w, uint64_t done, uint64_t pc);   // MKW_EARLY_READ_DRY
void mem_early_ev_log(void);                                    // every frame
int mem_early_ev_counts(char *b, int n);                        // the 600-frame line's counts, then reset
int mem_early_sub_bits(uint64_t p, uint64_t w, uint64_t *bits);   // memory_early_sub.c: fence w's pieces of page p
int mem_early_part_add(uint64_t page);   // its early reads wait for their part, from this submit on (MKW_EARLY_PART)
void mem_early_wait(uint64_t fence);   // frz_lock held: a's page gets its protection back; access:
                                                         // a fault at a (the byte touched)
#endif
