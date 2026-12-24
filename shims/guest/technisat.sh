# Derived from iMX6.J9/HMI in the variant's /tsd/etc/system/cpu.conf.
export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:/tsd/lib/common
export TSD_LOGCHANNEL=iMX6
export GRAPHICS_ROOT=/usr/lib/graphics/iMX6X
export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:/lib/dll:$GRAPHICS_ROOT:/tsd/lib/cda
/sbin/screen -c $GRAPHICS_ROOT/graphics.conf &
screenpid=$!
export TSD_COMMON_CONFIG=/tsd/etc/system/tsd.mibstd2.cpu.root.conf
/sbin/io-pkt-v6-hc
waitfor /dev/socket 2
/sbin/ifconfig lo0 127.0.0.1 up
/sbin/ifconfig -a
cd /tsd/bin/root || exit 1
on -p25 /tsd/bin/root/tsd.mibstd2.cpu.root -standalone -file=/proc/boot/cpu.lab -reset=/tmp/reset.count.cpu &
# CPU root spends four seconds waiting for the absent CDA power packet.
# Let it enter normal mode and register the local DSI domains first.
sleep 5
ls /dev/name/local
# The J5-managed DisplayManager asserts in PersClient.cpp:129 without its
# partner. Only signal readiness after QNX Screen publishes its virtual port.
waitfor /dev/screen/0/dpy-5 3 || exit 1
echo 1 >/tmp/displaymanager_screen_ready
echo 1 >/tmp/displaymanager_ready
export SYSTEM_RUNMODE=normal
export FONTCONFIG_PATH=/tsd/hmi
export TSD_COMMON_CONFIG=/tsd/etc/system/on.conf
export MALLOC_MMAP_PRIORITY=17
export LIBSEG=SIGSEGV,SIGILL,SIGBUS,SIGABRT
cd /tsd/hmi || exit 1
echo HMI-BEGIN
LD_PRELOAD=/lib/libsigsevfix.so.1:/lib/libmmappriofix.so.1 /bin/sh /tsd/hmi/runHMI.sh &
launcher=$!
sleep 4
echo SNAPSHOT
pidin ar
pidin threads
sleep 12
echo FINAL-PROCESSES
pidin ar
echo FINAL-END
pidin -p $screenpid mem
ls -R /dev/screen
if ! kill -0 "$screenpid"; then wait "$screenpid"; echo SCREEN-EXIT:$?; fi
if kill -0 "$launcher"; then echo LAUNCHER-ALIVE; else wait "$launcher"; echo LAUNCHER-EXIT:$?; fi
sloginfo
/bin/on /j9/bin/framej9 -Xmx24m -jcl:foun11 -Xbootclasspath:/tsd/hmi/ifs/tsd.mibstd2.hmi.v2.jxe:/tsd/hmi/ifs/MIBHMI.jxe:/j9/lib/charconv.zip:/j9/lib/jclFoundation11/locale.zip -classpath /j9 TechnisatFrame /dev/screen/0/win-*/*.bmp
echo FRAME-EXIT:$?
echo HMI-END
