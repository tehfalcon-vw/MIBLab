/* JNI jint TechnisatDsi.vaultBusy(). QEMU exposes only a busy bit. */
.syntax unified
.arm
.text
.global Java_TechnisatDsi_vaultBusy
.type Java_TechnisatDsi_vaultBusy,%function
Java_TechnisatDsi_vaultBusy:
    mov r0,#0
    push {r0-r3}
    movw ip,#252
    movt ip,#0x4d42
    orr ip,ip,ip
    pop {r0-r3}
    bx lr
