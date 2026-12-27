"""Functional check of the J5 peripheral against SP 800-38A F.2.1–2."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class J5RegisterTransfers(unittest.TestCase):
    def test_cbc(self):
        code = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
static unsigned reg[12];
static void put(unsigned a, unsigned v) {
    assert(a >= 0x411a1040 && a < 0x411a1070);
    reg[(a-0x411a1040)/4] = v;
}
#include "j5_aes.h"
int main(void) {
    unsigned key[] = {0x16157e2b,0xa6d2ae28,0x8815f7ab,0x3c4fcf09};
    unsigned plain[] = {0xe2bec16b,0x969f402e,0x117e3de9,0x2a179373,
                        0x578a2dae,0x9cac031e,0xac6fb79e,0x518eaf45};
    unsigned cipher[] = {0xacab4976,0x46b21981,0x9b8ee9ce,0x7d19e912,
                         0x9bcb8650,0xee197250,0x3a11db95,0xb2787691};
    J5Aes s = {0};
    for(unsigned enc = 0; enc < 2; enc++) {
        unsigned iv[] = {0x03020100,0x07060504,0x0b0a0908,0x0f0e0d0c};
        unsigned ctrl = 0x20000028 | (enc<<2);
        aes_pio(&s,AES_CTRL,ctrl,1,key,iv);
        aes_pio(&s,AES_CTRL+8,0,1,key,iv);
        aes_pio(&s,AES_CTRL+4,32,1,key,iv);
        for(unsigned b=0;b<2;b++) {
            for(unsigned i=0;i<4;i++) {
                assert(reg[4] == (ctrl|2));
                aes_pio(&s,AES_DATA_BASE+4*i,(enc?plain:cipher)[4*b+i],1,key,iv);
            }
            for(unsigned i=0;i<4;i++) {
                assert(reg[4] == (ctrl|1));
                assert(reg[8+i] == (enc?cipher:plain)[4*b+i]);
                aes_pio(&s,AES_DATA_BASE+4*i,0,0,key,iv);
            }
            assert(!memcmp(reg,cipher+4*b,16));
        }
        assert(reg[4] == (ctrl|0x40000000));
    }
}
"""
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp)/'test'
            flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'libcrypto'],
                                            text=True).split()
            subprocess.run(['clang', '-std=c11', '-Wall', '-Werror', '-I',
                            str(Path(__file__).parent/'shims'), '-x', 'c', '-', *flags,
                            '-o', binary], input=code, text=True, check=True)
            subprocess.run([binary], check=True)
