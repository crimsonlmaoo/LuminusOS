#!/system/bin/sh
# ============================================================================
# claude-usb-up.sh -- build configfs ADB gadget + functionfs and start adbd.
# Quest 2 LineageOS 21 GSI on Meta stock 4.19 kernel (no ACM/RNDIS needed).
# Root, permissive SELinux.  Safe to run repeatedly; never blocks init.
# ============================================================================
PATH=/system/bin:/system_ext/bin:/vendor/bin:$PATH
export PATH

G=/config/usb_gadget/g1
FFS=/dev/usb-ffs/adb
UDC_FILE=$G/UDC

log() { echo "claude-usb: $*" > /dev/kmsg 2>/dev/null; }

# ---------------------------------------------------------------- configfs ---
i=0
while [ ! -d /config/usb_gadget ]; do
    mount -t configfs none /config 2>/dev/null
    [ -d /config/usb_gadget ] && break
    i=$((i+1)); [ $i -ge 20 ] && break
    sleep 0.2
done

UDC=""
i=0
while [ $i -lt 30 ]; do
    UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    [ -n "$UDC" ] && break
    i=$((i+1)); sleep 1
done
[ -n "$UDC" ] || UDC=a600000.dwc3
log "start udc=$UDC adbd=$(getprop init.svc.adbd)"

# Make sure any adbd started too early (before /dev/usb-ffs/adb existed) is
# restarted after ep0 is available.
setprop ctl.stop adbd
i=0
while [ "$(getprop init.svc.adbd)" = running ] && [ $i -lt 20 ]; do
    sleep 0.1; i=$((i+1))
done

# Force AOSP configfs mode (not 0=legacy android_usb, not 2=vendor HAL owned)
setprop sys.usb.configfs 1
setprop persist.sys.usb.config adb

# ----------------------------------------------------------- create gadget ---
mkdir $G 2>/dev/null
mkdir $G/strings 2>/dev/null
mkdir $G/strings/0x409 2>/dev/null
mkdir $G/configs 2>/dev/null
mkdir $G/configs/b.1 2>/dev/null
mkdir $G/configs/b.1/strings 2>/dev/null
mkdir $G/configs/b.1/strings/0x409 2>/dev/null
mkdir $G/functions 2>/dev/null
mkdir $G/functions/ffs.adb 2>/dev/null

S=$(getprop ro.serialno)
[ -n "$S" ] || S=$(getprop ro.boot.serialno)
[ -n "$S" ] || { echo "Refusing USB gadget setup: no stock device serial property" >&2; exit 1; }
M=$(getprop ro.product.manufacturer)
[ -n "$M" ] || M=Oculus
P=$(getprop ro.product.model)
[ -n "$P" ] || P="Quest 2"

# Meta stock IDs: 2833:0086 is the PID Windows already has bound to WINUSB
# (HKLM\SYSTEM\CurrentControlSet\Enum\USB\VID_2833&PID_0086 -> Service=WINUSB).
# Do NOT use AOSP 18d1:4ee7 -- Windows has no driver bound for it here.
echo 0x0200 > $G/bcdUSB
echo 0x2833 > $G/idVendor
echo 0x0086 > $G/idProduct
echo 0x00   > $G/bDeviceClass
echo 0x00   > $G/bDeviceSubClass
echo 0x00   > $G/bDeviceProtocol
echo "$S"   > $G/strings/0x409/serialnumber
echo "$M"   > $G/strings/0x409/manufacturer
echo "$P"   > $G/strings/0x409/product
echo "adb"  > $G/configs/b.1/strings/0x409/configuration

# Microsoft OS descriptors, same as stock init.kona.usb.rc early-boot
echo 0x01      > $G/os_desc/b_vendor_code 2>/dev/null
echo "MSFT100" > $G/os_desc/qw_sign 2>/dev/null
echo 0x01      > $G/os_desc/use 2>/dev/null
[ -e $G/os_desc/b.1 ] || ln -s $G/configs/b.1 $G/os_desc/b.1 2>/dev/null

# ----------------------------------------------------- mount functionfs adb ---
mount_ffs() {
    mkdir -p /dev/usb-ffs 2>/dev/null
    chown 2000:1000 /dev/usb-ffs 2>/dev/null
    chmod 0775 /dev/usb-ffs 2>/dev/null
    mkdir -p $FFS 2>/dev/null
    chown 2000:1000 $FFS 2>/dev/null
    chmod 0770 $FFS 2>/dev/null
    if [ ! -e $FFS/ep0 ] && ! grep -q " $FFS " /proc/mounts 2>/dev/null; then
        mount -t functionfs -o uid=2000,gid=1000,rmode=0770,fmode=0660 adb $FFS 2>/dev/null
    fi
}
mount_ffs
[ -e $FFS/ep0 ] || log "WARN ep0 missing after functionfs mount ($(ls $FFS 2>/dev/null | tr '\n' ' '))"

# ----------------------------------------------------------------- start adbd ---
# adbd checks access("/dev/usb-ffs/adb/ep0") at startup; ep0 now exists.
setprop sys.usb.config adb
setprop ctl.start adbd

i=0
while [ $i -lt 40 ]; do
    [ "$(getprop sys.usb.ffs.ready)" = 1 ] && break
    if [ "$(getprop init.svc.adbd)" != running ]; then
        log "adbd not running ($(getprop init.svc.adbd)), retry start"
        setprop ctl.start adbd
    fi
    i=$((i+1)); sleep 0.5
done
log "after start: ffs.ready=$(getprop sys.usb.ffs.ready) init.svc.adbd=$(getprop init.svc.adbd) ep=$(ls $FFS 2>/dev/null | tr '\n' ' ')"

# ---------------------------------------------------- link ffs.adb + bind UDC ---
bind_adb() {
    echo "" > $UDC_FILE 2>/dev/null
    sleep 0.3
    rm -f $G/configs/b.1/f1 2>/dev/null
    mkdir -p $G/functions/ffs.adb 2>/dev/null
    ln -s $G/functions/ffs.adb $G/configs/b.1/f1
    echo "adb" > $G/configs/b.1/strings/0x409/configuration 2>/dev/null
    echo "$UDC" > $UDC_FILE
    setprop sys.usb.state adb
}

if [ "$(getprop sys.usb.ffs.ready)" = 1 ]; then
    cur=$(cat $UDC_FILE 2>/dev/null)
    f1=$(readlink $G/configs/b.1/f1 2>/dev/null)
    case "$f1" in *functions/ffs.adb) lk=1 ;; *) lk=0 ;; esac
    if [ -z "$cur" ] || [ "$cur" = none ] || [ "$lk" != 1 ]; then
        bind_adb
    fi
    log "bound: udc=$(cat $UDC_FILE 2>/dev/null) f1=$(readlink $G/configs/b.1/f1 2>/dev/null) state=$(cat /sys/class/udc/$UDC/state 2>/dev/null)"
fi

# --------------------------------------------------------------- watchdog ---
# If usbd / vendor.usb_default (Meta HAL) later unbinds the UDC or rewires the
# configuration away from ffs.adb and fails, put ADB back.  If the vendor path
# works, the checks pass and nothing is touched.
n=0
while [ $n -lt 180 ]; do
    sleep 2
    n=$((n+1))
    if ! grep -q " $FFS " /proc/mounts 2>/dev/null || [ ! -e $FFS/ep0 ]; then
        mount_ffs
    fi
    if [ "$(getprop init.svc.adbd)" != running ]; then
        log "watchdog: adbd=$(getprop init.svc.adbd), starting"
        setprop ctl.start adbd
    fi
    [ "$(getprop sys.usb.ffs.ready)" = 1 ] || continue
    cur=$(cat $UDC_FILE 2>/dev/null)
    f1=$(readlink $G/configs/b.1/f1 2>/dev/null)
    case "$f1" in *functions/ffs.adb) lk=1 ;; *) lk=0 ;; esac
    if [ -z "$cur" ] || [ "$cur" = none ] || [ "$lk" != 1 ]; then
        log "watchdog: re-assert (udc='$cur' f1='$f1' state=$(getprop sys.usb.state))"
        echo "" > $UDC_FILE 2>/dev/null
        sleep 0.5
        for l in $G/configs/b.1/f*; do
            [ -L "$l" ] || continue
            rm -f "$l" 2>/dev/null
        done
        setprop sys.usb.configfs 1
        setprop sys.usb.config adb
        bind_adb
    fi
done
log "watchdog done state=$(getprop sys.usb.state) udc=$(cat $UDC_FILE 2>/dev/null)"
exit 0
