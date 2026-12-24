export GRAPHICS_ROOT=/extbin/apps/usr/lib/graphics/jacinto6
export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:$GRAPHICS_ROOT
if test "$MIBLAB_DISPLAY" = 1; then
    mkdir -p /ffs/etc
    if ! test -f /ffs/etc/trace_config.json; then
        cp /proc/boot/trace_config.json /ffs/etc/
    fi
fi
procman -n &
if test "$MIBLAB_DISPLAY" = 1; then
    export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:/extbin/apps/lib
    SlogPrinter &
    screen-cda -c $GRAPHICS_ROOT/graphics.conf &
    spid=$!
    waitfor /dev/screen/0/dpy-2 12
    /proc/boot/pixmap
    result=$?
    # The display node can appear before Screen accepts its first context.
    for delay in 1 2 4; do
        if test "$result" != 30; then break; fi
        echo SCREEN-CONTEXT-RETRY:$delay
        sleep "$delay"
        /proc/boot/pixmap
        result=$?
    done
    echo PIXMAP:$result
    devb-ram ram capacity=32768,address=0x6a000000 blk delwri=0 &
    waitfor /dev/hd2t77 4
    mount -t qnx4 /dev/hd2t77 /persistence || exit 1
    mkdir -p /persistence/coredumps
    mkdir -p /persistence/persistence_bkup || exit 1
    mount
    on -p 10 EasyLinkMgr &
    ECD -j -v2 &
    # EasyLink_open exits the whole client with status 0 on missing files.
    waitfor /tmp/EasyLinkReady.lock 45 || exit 1
    waitfor /tmp/EasyLinkReady.txt 5 || exit 1
    echo EASYLINK-READY
    if test -x /proc/boot/SystemManager; then
        /proc/boot/SystemManager -m400,500 &
    else
        /ifs2/SystemManager &
    fi
    /ifs2/PersistenceManager -t &
    /ifs2/PersistenceServices &
    if test "$MIBLAB_DELPHI_UI" = 1; then
        mkdir -p /persistence/phone || exit 1
        /extbin/apps/bin/PhoneServer -v1 -t &
    fi
    /ifs2/DisplayManagement -z &
    /ifs2/CarServices -p12 -t &
    /ifs2/InfotainmentRecorder -n &
    /extbin/apps/bin/TunerManager -v1 -g60002 -t &
    /extbin/apps/bin/TunerManager_SDARS &
    /ifs2/AudioManager -v1 -t &
    audio_pid=$!
    if test "$MIBLAB_DELPHI_UI" = 1; then
        /ifs2/WavePlayer -f/extbin/apps/cfg/wavePlayerCfg.xml &
    fi
    /extbin/apps/bin/MediaHandler -c/extbin/apps/cfg/MHConfig.cfg &
    /extbin/apps/bin/MediaServer -c/extbin/apps/cfg/MediaServerConfig.xml -t &
    /ifs2/PictureServices &
    sleep 3
fi
/ifs2/ImageLoader &
ls -l /extbin/apps/hmi/Resources/skin1/ambienceColorMap.res
if test "$MIBLAB_DISPLAY" = 1; then
    (sleep 15; exec /extbin/apps/bin/SysServices) &
    . /proc/boot/runDisplay.sh
else
    . ./runHMI.sh
fi
child=$!
echo CHILD:$child
on -p 2 ksh -c 'echo SNAPSHOT; pidin ar; pidin threads; ls /dev; ls /dev/shmem'
if kill -0 "$child"; then echo HMI-ALIVE:$child; else echo HMI-STOPPED; fi
