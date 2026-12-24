# Guest-only commands, evaluated by the Delphi boot shell.
echo MIBLAB-BEGIN
export LD_LIBRARY_PATH=/ifs2:$LD_LIBRARY_PATH:/extbin/apps/J9/bin:/extbin/apps/J9/lib
export JAVA_HOME=/ifs2
export LD_BOOTLIBRARY_PATH=$LD_LIBRARY_PATH
devb-ram ram capacity=32768,address=0x60000000 blk delwri=0 &
waitfor /dev/hd0t77 4
mount -t qnx4 /dev/hd0t77 /ramdisk || exit 1
if test -f /ramdisk/miblab-proof; then
    read old </ramdisk/miblab-proof
    echo PREVIOUS:$old
fi
echo MIBLAB > /ramdisk/miblab-proof
read proof </ffs/miblab-proof
echo READ:$proof
devb-ram ram capacity=262144,address=0x62000000,nodinit &
waitfor /dev/hd1 4
mount -t dos -o ro /dev/hd1 /assets || exit 1
mount
ls -lL /extbin/apps/hmi/Resources/skin0/images.mcf
ls /ifs1
ls -l /ifs2/j9
cd /extbin/apps/hmi/HMI || exit 1
/ifs2/j9 -jcl:foun11 -Xbootclasspath:/ifs1/delphi.jxe:/ifs1/MIBHMI.jxe:jar/TestInterface-H29.319.29.3.jar:/extbin/apps/J9/lib/charconv.zip:/extbin/apps/J9/lib/jclFoundation11/locale.zip:jar/GEM.jar:lib/bcprov-jdk14.jar:/extbin/apps/J9/lib/jclFoundation11/ext/j9jce.jar -version
echo VERSION:$?
sleep 1 && echo CLOCK-TICK
