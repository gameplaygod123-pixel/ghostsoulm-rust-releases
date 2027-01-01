# Local build for the unsigned 0.2.5 desktop worker picker.
# The owned PathBuf just returned by current_exe is moved to Command
# instead of duplicating its allocation and freeing the original.
# rdi=capacity, r14=bytes, r12=len, r15=args. Preserve the original
# launch path except for [trade, --gap, value, --serial, ...].
.text
    mov r13, r14
    cmp r12, 26
    jb keep
    cmp qword ptr [rbp + 0x3a0], 4
    jb keep
    cmp qword ptr [r15 + 16], 5
    jne keep
    mov rax, [r15 + 8]
    cmp dword ptr [rax], 0x64617274        # trad
    jne keep
    cmp byte ptr [rax + 4], 0x65           # e
    jne keep
    cmp qword ptr [r15 + 88], 8            # --serial, not --scheduled
keep:
    .org 49, 0x90
    mov qword ptr [rsp + 0x100], rdi
    # Only MOV instructions in the retained Command initialization.
    # ZF is still set only for a matching command.
    .org 0xf0, 0x90
    jne finish
    lea rdx, [r13 + r12 - 15]
    mov eax, [rdx]
    or al, 0x20
    cmp eax, 0x74737572                       # Rust / rust
    jne finish
    mov dword ptr [rdx], 0x736d6547           # Gems
finish:
    mov r8d, 8
    mov r12d, r8d
    .org 0x113, 0x90

