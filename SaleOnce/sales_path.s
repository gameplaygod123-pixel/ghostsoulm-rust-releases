# Local build for the unsigned 0.2.5 desktop worker picker.
# The owned PathBuf just returned by current_exe is moved to Command
# instead of duplicating its allocation and freeing the original.
# rdi=capacity, r14=bytes, r12=len, r15=args. Preserve the original
# launch path except for the two trade modes. Both are validated by the
# dedicated worker, including the timed option placed before --serial.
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

# Creator Lv.60. The classifier has already checked the two headers,
# 60/60, the button template and green fill, or the existing CLEAR stamp.
# rcx points to {state,row_y,button_x,button_y} in 1920x1080 coordinates.
# edx is the scanner's signed miss counter. State 0 waits and increments
# the counter. Use a negative value for one pending sample, local to
# this screen and attempt. Only the original state 3 can authorize a tap.
.macro check_level60
    mov eax, dword ptr [rcx]
    cmp eax, 3
    je 1f
    test edx, edx
    jns 5f
    xor edx, edx
    jmp 5f
1:
    mov r8d, dword ptr [rcx+8]
    sub r8d, 1760
    add r8d, 12
    cmp r8d, 24
    ja 4f
    mov r8d, dword ptr [rcx+12]
    mov r9d, r8d
    sub r9d, dword ptr [rcx+4]
    add r9d, 14
    cmp r9d, 28
    ja 4f
    # After the scanner's increment, edx = -1 - previous_button_y.
    # Accept at most 4 logical pixels of vertical drift across frames.
    lea r9d, [rdx+r8+5]
    cmp r9d, 8
    jbe 3f
    mov edx, -2
    sub edx, r8d
    xor eax, eax
    jmp 5f
3:
    xor edx, edx
    jmp 5f
4:
    test edx, edx
    jns 6f
    xor edx, edx
6:
    xor eax, eax
5:
.endm

    .org 0x120, 0x90
    # Leaf at the original classifier dispatch. CALL adds an 8-byte return
    # address; the result starts at caller rsp+0xe0. EDI is the loop counter.
    lea rcx, [rsp+0xe8]
    mov edx, edi
    check_level60
    mov edi, edx
    ret
    .org 0x1c0, 0x90

    # Normal Windows x64 test entry, deliberately excluded from the desktop.
    .globl check_level60_test
check_level60_test:
    check_level60
    shl rdx, 32
    or rax, rdx
    ret

