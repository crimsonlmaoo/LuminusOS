# LuminusOS Android manifests

`hzos.xml` is a local manifest for [repo](https://source.android.com/docs/setup/download). It adds the
LuminusOS Android components and Meta's kernel source to a normal LineageOS checkout.

| Path in the Android tree | Source |
|---|---|
| `device/meta/hollywood` | `device/meta/hollywood` in this repository |
| `vendor/meta/hollywood` | `vendor/meta/hollywood` in this repository |
| `hzos/horizon` | `horizon` in this repository |
| `hzos/identity` | `identity` in this repository |
| `hzos/ui/hzos-shell` | `ui/hzos-shell` in this repository |
| `kernel/qcom/kona` | [facebookincubator/oculus-linux-kernel](https://github.com/facebookincubator/oculus-linux-kernel), branch `oculus-quest2-kernel-master` (path required by Meta's audio techpack symlinks) |

repo cannot check out a single directory of a repository, and Soong ignores `Android.bp` files behind
symlinks. So each Android component directory is split to a `split/*` branch of this repository first.

## Usage

Commit your changes, then create the branches. This only adds local branches, nothing is pushed.

```sh
cd ${LUMINUSOS_ROOT}
bash manifests/make-splits.sh            # show what would be done
bash manifests/make-splits.sh --apply
```

`git subtree` is required. It is part of Git for Windows and of the `git` package in Ubuntu.

Then set up the Android tree on a Linux file system, not below `/mnt`:

```sh
mkdir -p ~/android/luminusos && cd ~/android/luminusos
repo init -u https://github.com/LineageOS/android.git -b lineage-21.0 --git-lfs --no-clone-bundle
mkdir -p .repo/local_manifests
cp ${LUMINUSOS_ROOT}/manifests/hzos.xml .repo/local_manifests/
repo sync -c -j8
```

The manifest targets the public LuminusOS repository. If git complains
about dubious ownership, run `git config --global --add safe.directory ${LUMINUSOS_ROOT}/.git`.

After more changes to LuminusOS, run `make-splits.sh --apply` again, followed by
`repo sync device/meta/hollywood vendor/meta/hollywood hzos/horizon hzos/identity hzos/ui/hzos-shell`.
Blobs in `vendor/meta/hollywood/proprietary` survive this.

## Notes

- **LineageOS 22.2:** use `-b lineage-22.2`. `hzos.xml` does not need changes.
- **Kernel version:** the pinned commit matches stock build `52371960014100150`. To find the one for
  another build, search the branch for the build number in the commit messages: `5237196.1410.150` is
  `5237196` `001410` `0150`.
- **roomservice.xml:** not needed. `lunch` only uses it for devices that are hosted by LineageOS.
