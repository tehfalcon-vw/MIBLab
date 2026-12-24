// A8 monitor vector at 0x08. Pass the stock service ID and argument
// pointer to the board plugin. Default to failure if it is absent.
.syntax unified
.arm
cmp r12, #0x100
beq actlr
movw r12, #0
movt r12, #0x4fff
mov r1, #1
str r1, [r12, #8]
str r3, [r12, #4]
str r0, [r12]
ldr r0, [r12, #8]
movs pc, lr
actlr:
mcr p15, 0, r0, c1, c0, 1
isb
movs pc, lr
