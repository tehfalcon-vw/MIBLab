# Sourced only in live mode. No host text is evaluated by the guest shell.
echo LIVE-INPUT
while kill -0 "$child"; do
    if test -e /tmp/miblab.touch; then sleep 1; continue; fi
    /proc/boot/labkey >/tmp/miblab.coords
    lab_key=$?
    case "$lab_key" in
        0) ;;
        21|22)
            echo 1 >/tmp/lab.service
            on -p 25 /extbin/apps/bin/keysim 8 P
            sleep 12
            on -p 25 /extbin/apps/bin/keysim 8 R
            ;;
        30|31|32|33|34|35|36|37|38|40|41)
            lab_op=$lab_key
            . /labfs/media.sh
            continue ;;
        98) echo 1 >/tmp/miblab.touch; continue ;;
        99) break ;;
        [1-9]|1[0-6]|19|20)
            echo LIVE-INPUT:$lab_key
            # Avoid stretching a short press into a service-mode hold during rendering.
            on -p 25 /extbin/apps/bin/keysim "$lab_key" E
            echo LIVE-EXIT:$?
            ;;
        *) echo LIVE-ERROR:$lab_key; break ;;
    esac
    sleep 1
done
echo MIBLAB-LIVE-END
