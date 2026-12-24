sleep 35
echo MENU-INPUT
on -p 25 /extbin/apps/bin/keysim 8 E
echo MENU-EXIT:$?
if test "$MIBLAB_GL" = 1; then
    # Explicit visual feedback prevents RADIO racing the first MENU under load.
    wait_display() {
        remaining=$2
        while test "$remaining" -gt 0; do
            /proc/boot/labwait
            if test "$?" = "$1"; then echo FRAME-READY:$1; return 0; fi
            sleep 4
            remaining=$((remaining - 4))
        done
        echo FRAME-TIMEOUT:$1
        return 1
    }
    sleep 110
    if test "$MIBLAB_LIVE" = 1; then wait_display 1 48; else wait_display 1 340; fi
    sleep 20
    if test "$MIBLAB_LIVE" = 1; then
        . /proc/boot/live.sh
    else
        echo RADIO-INPUT
        on -p 25 /extbin/apps/bin/keysim 1 E
        echo RADIO-EXIT:$?
        wait_display 2 150
        sleep 35
        echo RETURN-INPUT
        on -p 25 /extbin/apps/bin/keysim 8 E
        echo RETURN-EXIT:$?
        sleep 80
    fi
elif test "$MIBLAB_DELPHI_UI" = 1; then
    sleep 230
else
    sleep 125
fi
if kill -0 "$child"; then echo DISPLAY-J9-ALIVE:$child; fi
if ! kill -0 "$audio_pid"; then wait "$audio_pid"; echo AUDIO-EXIT:$?; fi
echo FINAL-PROCESSES
pidin ar
echo FINAL-END
pidin -p "$child" mem
echo DISPLAY-ATTEMPT
pidin -p $spid threads
ls -lR /dev/screen
if test -e /dev/screen; then echo SCREEN:yes; else echo SCREEN:no; fi
for file in /dev/screen/0/dpy-2 /dev/screen/0/win-0/win-0; do
 while IFS= read -r line; do echo "$line"; done < "$file"
done
# Dedicated scratch disk so captures never change a saved lab volume.
devb-ram ram capacity=32768,address=0x61000000 blk delwri=0 &
waitfor /dev/hd3t77 4
if mount -t qnx4 /dev/hd3t77 /capture; then
    for index in 1 2 3; do
        cp /dev/screen/0/win-0/win-0-$index.bmp /capture/$index.bmp && echo COPIED:$index
    done
    ls -l /capture
fi
