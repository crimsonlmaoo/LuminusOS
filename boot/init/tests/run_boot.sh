#!/bin/sh
# Boot a tar of a fake ramdisk in private user, mount and PID namespaces. Needs no privileges
# and touches nothing outside them. Usage: run_boot.sh RAMDISK.tar [NAME=VALUE ...]
set -eu
tar=$1
shift
# The archive is opened first: under WSL it lives below /mnt, which the new root covers.
exec unshare --user --map-root-user --mount --pid --fork --kill-child sh -euc '
  mount --make-rprivate /
  mount -t tmpfs tmpfs /mnt
  mkdir /mnt/image
  mount -t tmpfs tmpfs /mnt/image  # the system partition is not part of the ramdisk
  tar -xf - --no-same-owner -C /mnt
  cd /mnt
  exec env -i PATH=/bin "$@" "$(command -v chroot)" . /init </dev/null
' sh "$@" <"$tar"
