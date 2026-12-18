/* Partial-link script for bm_n6c_stack.o (ld -r).
 * Gathers every zero-init section of the stack into one output section,
 * .bm_n6c_bss, so the firmware linker script can place it in DRAM: the
 * ~400 KB does not fit in the N6's SRAM1 (1 MB, already full).
 * The firmware does not zero it at boot: bmn_init() does (bmn_api.c). */
SECTIONS
{
  .bm_n6c_bss (NOLOAD) : { *(.bss .bss.* COMMON) }
}
