export GRAPHICS_ROOT=/extbin/apps/usr/lib/graphics/jacinto6
export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:$GRAPHICS_ROOT
procman -n &
if test "$MIBLAB_DISPLAY" = 1; then
    export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:/extbin/apps/lib
    SlogPrinter &
    screen-cda -c $GRAPHICS_ROOT/graphics.conf &
    spid=$!
    waitfor /dev/screen/0/dpy-2 12
    /proc/boot/pixmap
    echo PIXMAP:$?
    /extbin/apps/bin/SysServices &
    /ifs2/PersistenceManager &
    /ifs2/PersistenceServices &
    /ifs2/DisplayManagement &
    /ifs2/CarServices &
    /ifs2/InfotainmentRecorder &
    /ifs2/AudioManager &
    /ifs2/PictureServices &
    sleep 3
fi
/ifs2/ImageLoader &
ls -l /extbin/apps/hmi/Resources/skin1/ambienceColorMap.res
if test "$MIBLAB_DISPLAY" = 1; then
    . /proc/boot/runDisplay.sh
else
    . ./runHMI.sh
fi
child=$!
echo CHILD:$child
on -p 2 ksh -c 'echo SNAPSHOT; pidin ar; pidin threads; ls /dev; ls /dev/shmem'
if kill -0 "$child"; then echo HMI-ALIVE:$child; else echo HMI-STOPPED; fi
