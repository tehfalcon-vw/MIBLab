# Translate the lab's physical buttons into org.dsi.ifc.keypanel.Constants.
# The Java adapter consumes and deletes one numeric request at a time.
echo LIVE-INPUT
while true; do
    if ! test -e /tmp/miblab.key; then
        if test -e /tmp/miblab.touch; then sleep 1; continue; fi
        /labgl/labkey >/tmp/miblab.coords
        lab_button=$?
        case "$lab_button" in
            30|31|32|33|34|35|36|37|38|40|41)
                lab_op=$lab_button
                . /labfs/media.sh
                continue ;;
            # An internal persistence request, never sent to the key panel.
            96) echo 996 >/tmp/miblab.key || break; continue ;;
            98) echo 1 >/tmp/miblab.touch; continue ;;
            99) break ;;
            0) lab_event= ;;
            1) lab_event=15 ;;
            2) lab_event=1 ;;
            3) lab_event=3 ;;
            4) lab_event=50 ;;
            5) lab_event=4 ;;
            6) lab_event=5 ;;
            7) lab_event=6 ;;
            8) lab_event=78 ;;
            9) lab_event=8 ;;
            10) lab_event=9 ;;
            11) lab_event=11 ;;
            12) lab_event=12 ;;
            13) lab_event=10 ;;
            14) lab_event=14 ;;
            15) lab_event=13 ;;
            16) lab_event=7 ;;
            19) lab_event=88 ;;
            20) lab_event=86 ;;
            21) echo 1 >/tmp/lab.service; lab_event=901 ;;
            22) echo 1 >/tmp/lab.service; lab_event=902 ;;
            *) echo LIVE-ERROR:$lab_button; break ;;
        esac
        if test -n "$lab_event"; then
            echo LIVE-INPUT:$lab_event
            echo "$lab_event" >/tmp/miblab.key || break
        fi
    fi
    sleep 1
done
echo MIBLAB-LIVE-END
