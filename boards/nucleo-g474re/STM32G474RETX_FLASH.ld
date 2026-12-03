/* NUCLEO-G474RE, standalone GNU ld layout for this ThreadX demo.
 * No bootloader or offset. The first two vector words are the MSP and PC.
 */
MEMORY {
    FLASH (rx)  : ORIGIN = 0x08000000, LENGTH = 512K
    RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 128K
}
ENTRY(Reset_Handler)
_estack = ORIGIN(RAM) + LENGTH(RAM);

SECTIONS {
    .isr_vector ORIGIN(FLASH) : { KEEP(*(.isr_vector)) } > FLASH
    .text : {
        *(.text) *(.text.*) *(.glue_7 .glue_7t .eh_frame)
        KEEP(*(.init)) KEEP(*(.fini))
        . = ALIGN(4);
    } > FLASH
    .rodata : { *(.rodata) *(.rodata.*) . = ALIGN(4); } > FLASH
    .ARM.extab : { *(.ARM.extab* .gnu.linkonce.armextab.*) } > FLASH
    .ARM.exidx : {
        __exidx_start = .; *(.ARM.exidx* .gnu.linkonce.armexidx.*) __exidx_end = .;
    } > FLASH

    /* newlib's __libc_init_array expects bounds even for empty arrays. */
    .preinit_array : {
        PROVIDE_HIDDEN(__preinit_array_start = .); KEEP(*(.preinit_array*))
        PROVIDE_HIDDEN(__preinit_array_end = .);
    } > FLASH
    .init_array : {
        PROVIDE_HIDDEN(__init_array_start = .);
        KEEP(*(SORT(.init_array.*))) KEEP(*(.init_array))
        PROVIDE_HIDDEN(__init_array_end = .);
    } > FLASH
    .fini_array : {
        PROVIDE_HIDDEN(__fini_array_start = .);
        KEEP(*(SORT(.fini_array.*))) KEEP(*(.fini_array))
        PROVIDE_HIDDEN(__fini_array_end = .);
    } > FLASH

    /* Reset_Handler copies [_sidata, ...) to [_sdata, _edata), then zeros BSS. */
    .data : {
        . = ALIGN(4); _sdata = .; *(.data) *(.data.* .RamFunc*)
        . = ALIGN(4); _edata = .;
    } > RAM AT> FLASH
    _sidata = LOADADDR(.data);
    .bss (NOLOAD) : {
        . = ALIGN(4); _sbss = .; *(.bss) *(.bss.*) *(COMMON)
        . = ALIGN(4); _ebss = .;
    } > RAM
    .ARM.attributes 0 : { *(.ARM.attributes) }
}
ASSERT(SIZEOF(.isr_vector) == 118 * 4, "incomplete STM32G474 vector table")
ASSERT(ALIGN(_ebss, 8) + 0x200 + 0x400 <= _estack, "insufficient heap/stack headroom")
