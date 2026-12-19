#!/usr/bin/env bash
# The work directory must be new. Never repurpose a user's Android tree.
set -euo pipefail
top=$(cd "$(dirname "$0")/.." && pwd -P)
cd "$top"
[[ $# == 1 ]] || { echo 'usage: ci/build.sh --check | /new/build/directory' >&2; exit 2; }
if [[ $1 == --check ]]; then
    work=$(mktemp -d /tmp/yarp-alioth.XXXXXXXX)
else
    [[ $1 == /* && ! -e $1 && ! -L $1 ]] || exit 2
    work=$(realpath -m -- "$1")
    [[ $work != *[[:space:]]* && "$work/" != "$top/"* ]] || exit 2
    [[ $(git rev-parse --show-toplevel) == "$top" ]] || exit 2
    revision=$(git rev-parse --verify HEAD)
    changes=$(git status --porcelain)
    [[ -z $changes ]] || { echo 'commit source changes before packaging' >&2; exit 2; }
    mkdir -m 700 "$work"
fi
src=$work/android
bin=$work/bootstrap
report=$work/reports
export REPO_CONFIG_DIR="$work/repo-config" XDG_CACHE_HOME="$work/cache" PYTHONDONTWRITEBYTECODE=1
mkdir "$src" "$report" "$REPO_CONFIG_DIR"
exec > >(tee "$report/build.log") 2>&1
trap 'df -h "$work"; free -h' EXIT
echo "Work directory: $work"

python3 tools/inputs.py --bootstrap "$bin"
cp prebuilt/SHA256SUMS "$report/hardware.sha256"
cp ci/inputs.sha256 "$report/bootstrap.sha256"
cp ci/diagnostic.patch "$report/"

export GIT_TERMINAL_PROMPT=0
export GIT_CONFIG_GLOBAL="$work/gitconfig"
git config --global user.name "Alioth builder"
git config --global user.email "alioth-builder@example.invalid"
git config --global http.version HTTP/1.1
git -C "$bin/manifest" init -b main
git -C "$bin/manifest" add -- '*.xml'
git -C "$bin/manifest" commit -m "Verified TWRP-Test minimal manifest"
cd "$src"
repo="$bin/repo"
"$repo" init -u "file://$bin/manifest" -b main --depth=1 --no-clone-bundle \
  --no-use-superproject --repo-rev=v2.54
mkdir -p .repo/local_manifests
cp "$top/ci/critical.xml" .repo/local_manifests/

projects=()
manifest_args=()
pin_options=()
if [[ $1 == --check ]]; then
    manifest="$report/manifest-selected.xml"
    python3 "$top/tools/inputs.py" --projects >"$report/projects.txt"
    mapfile -t projects <"$report/projects.txt"
    # An empty list would sync all of Android.
    (( ${#projects[@]} > 0 )) || exit 1
else
    printf '%s\n' "$revision" >"$report/device-commit.txt"
    manifest="$report/manifest-pinned.xml"
    manifest_args=(-r)
    pin_options=(--all-revisions)
fi
sync_args=(-c --no-tags --no-clone-bundle --fail-fast "${projects[@]}")
"$repo" sync -j4 "${sync_args[@]}" || "$repo" sync -j2 "${sync_args[@]}"
"$repo" manifest "${manifest_args[@]}" -o "$manifest"
python3 "$top/tools/inputs.py" --offline --bootstrap "$bin" --resolved "$manifest" \
    --checkout "$src" "${pin_options[@]}"

test -d bootable/recovery/gui2
test -f vendor/twrp/config/common.mk
test -d external/lvgl
git -C bootable/recovery apply --whitespace=error "$report/diagnostic.patch"
cp -R "$top/yarp/." bootable/recovery/
git -C bootable/recovery diff --check
python3 "$top/tools/verify.py" --sources bootable/recovery

dev=device/xiaomi/alioth
mkdir -p device/xiaomi
mkdir "$dev"
cp -R "$top"/{AndroidProducts.mk,BoardConfig.mk,device.mk,twrp_alioth.mk,recovery,sepolicy} "$dev/"
cp -R "$bin/prebuilt" "$dev/"
cp "$top/prebuilt/SHA256SUMS" "$dev/prebuilt/"
(cd "$dev/prebuilt" && sha256sum --strict --check SHA256SUMS)
if [[ $1 == --check ]]; then
    echo 'Verified pinned sources, diagnostic patch and device inputs. No boot image built.'
    exit 0
fi

# Only prune the new, ephemeral runner checkout, after capturing all revisions.
if [[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted &&
      "$work" == "${RUNNER_TEMP:?}/alioth-build" && "$PWD" == "$src" ]]; then
    # BoardConfigSoong.mk reads the recovery revision and dirty bit at lunch.
    if [[ -L bootable/recovery/.git ]]; then
        cp -aL bootable/recovery/.git "$work/recovery-git"
        unlink bootable/recovery/.git
        mv "$work/recovery-git" bootable/recovery/.git
    fi
    rm -rf -- "$src/.repo"
    git -C bootable/recovery rev-parse --verify HEAD
fi
df -h .
export ALLOW_MISSING_DEPENDENCIES=true
export OUT_DIR=out
export GOMAXPROCS=2
# Keep AOSP's shell functions independent of the wrapper's strict shell flags.
bash -c 'source build/envsetup.sh && lunch twrp_alioth-bp2a-eng && m -j2 bootimage'

image="$src/out/target/product/alioth/boot.img"
python3 "$top/tools/verify.py" "$image" | tee "$report/inspection.json"
mkdir "$work/artifact"
cp "$image" "$report"/{manifest-pinned.xml,inspection.json,device-commit.txt} \
    "$report"/{hardware.sha256,bootstrap.sha256,diagnostic.patch} "$work/artifact/"
cd "$work/artifact"
sha256sum boot.img *.xml *.json *.txt *.sha256 *.patch >SHA256SUMS
python3 "$top/tools/verify.py" --artifact "$PWD"
