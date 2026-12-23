sleep 170
if kill -0 "$child"; then echo DISPLAY-J9-ALIVE:$child; fi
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
waitfor /dev/hd2t77 4
if mount -t qnx4 /dev/hd2t77 /capture; then
    for index in 1 2 3; do
        cp /dev/screen/0/win-0/win-0-$index.bmp /capture/$index.bmp && echo COPIED:$index
    done
    ls -l /capture
fi
