#![no_std]
core::arch::global_asm!(include_str!("sales_path.s"), options(raw));

