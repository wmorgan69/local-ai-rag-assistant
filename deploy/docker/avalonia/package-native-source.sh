#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
    printf 'Usage: %s <output.tar.gz> <SkiaSharp-source-checkout> <HarfBuzzSharp-source-checkout>\n' "$0" >&2
    exit 2
fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/../../.." && pwd)"
output_path="$1"
skiasharp_source="$(cd -- "$2" && pwd)"
harfbuzz_source="$(cd -- "$3" && pwd)"

for command in find git python3 tar sha256sum tee; do
    command -v "$command" >/dev/null 2>&1 || {
        printf 'Required command not found: %s\n' "$command" >&2
        exit 1
    }
done

verify_source() {
    local source="$1"
    local expected_commit="$2"
    local expected_skia="$3"
    local expected_depot_tools="$4"

    [[ "$(git -C "$source" rev-parse HEAD)" == "$expected_commit" ]] || {
        printf 'Unexpected source commit in %s\n' "$source" >&2
        return 1
    }
    [[ "$(git -C "$source/externals/skia" rev-parse HEAD)" == "$expected_skia" ]] || {
        printf 'Unexpected Skia submodule commit in %s\n' "$source" >&2
        return 1
    }
    [[ "$(git -C "$source/externals/depot_tools" rev-parse HEAD)" == "$expected_depot_tools" ]] || {
        printf 'Unexpected depot_tools submodule commit in %s\n' "$source" >&2
        return 1
    }

    python3 "$source/externals/skia/tools/git-sync-deps"
}

verify_source \
    "$skiasharp_source" \
    9699cdf046a989423a5e5eca68e7fd813486d81c \
    4bed689c9c9eb77a120c6a9d54af6a572c85d1c2 \
    42cf2acbaee8f149fdc08661eece63aaf271b4bc
verify_source \
    "$harfbuzz_source" \
    64f24b1cddb68d30ec0ac6b661964178fc21d5ec \
    30abf4a0dcd3006f3a555e46906151e486f87b6e \
    8fecc592a290769242d5098666cee8d29b7f0523

nuget_packages_root="${NUGET_PACKAGES:-$HOME/.nuget/packages}"
output_parent="$(dirname -- "$output_path")"
mkdir -p -- "$output_parent"
output_path="$(cd -- "$output_parent" && pwd)/$(basename -- "$output_path")"
if [[ -e "$output_path" || -e "$output_path.sha256" ]]; then
    printf 'Refusing to overwrite an existing source bundle or checksum: %s\n' "$output_path" >&2
    exit 1
fi
case "$output_path" in
    "$skiasharp_source"/*|"$harfbuzz_source"/*)
        printf 'The source bundle must be outside the source checkouts.\n' >&2
        exit 1
        ;;
esac

staging="$(mktemp -d)"
trap 'rm -rf -- "$staging"' EXIT

symlink_excludes=()
stage_missing_git_symlinks() {
    local source="$1"
    local archive_root="$2"
    local git_entry repo entry metadata mode path target relative_repo archive_path link_path

    while IFS= read -r -d '' git_entry; do
        repo="${git_entry%/.git}"
        while IFS= read -r -d '' entry; do
            metadata="${entry%%$'\t'*}"
            mode="${metadata%% *}"
            [[ "$mode" == 120000 ]] || continue

            path="${entry#*$'\t'}"
            [[ -L "$repo/$path" ]] && continue
            target="$(git -C "$repo" show ":$path")"
            if [[ "$repo" == "$source" ]]; then
                archive_path="$path"
            else
                relative_repo="${repo#"$source"/}"
                archive_path="$relative_repo/$path"
            fi
            link_path="$staging/symlinks/$archive_root/$archive_path"
            mkdir -p -- "$(dirname -- "$link_path")"
            ln -s -- "$target" "$link_path"
            symlink_excludes+=("$(basename -- "$source")/$archive_path")
        done < <(git -C "$repo" ls-files -s -z)
    done < <(find "$source" -name .git -prune -print0)
}

mkdir -p -- "$staging/licenses"
cp "$repo_root/apps/dotnet-avalonia/AvaloniaApp/THIRD-PARTY-NOTICES.txt" \
    "$staging/licenses/THIRD-PARTY-NOTICES.txt"
cp "$repo_root/apps/dotnet-avalonia/AvaloniaApp/MIT-LICENSE.txt" \
    "$staging/licenses/MIT-LICENSE.txt"
cp "$nuget_packages_root/skiasharp.nativeassets.linux/2.88.9/LICENSE.txt" \
    "$staging/licenses/SkiaSharp-MIT-LICENSE.txt"
cp "$nuget_packages_root/skiasharp.nativeassets.linux/2.88.9/THIRD-PARTY-NOTICES.txt" \
    "$staging/licenses/SkiaSharp-THIRD-PARTY-NOTICES.txt"
cp "$nuget_packages_root/harfbuzzsharp.nativeassets.linux/8.3.1.1/LICENSE.txt" \
    "$staging/licenses/HarfBuzzSharp-MIT-LICENSE.txt"
cp "$nuget_packages_root/harfbuzzsharp.nativeassets.linux/8.3.1.1/THIRD-PARTY-NOTICES.txt" \
    "$staging/licenses/HarfBuzzSharp-THIRD-PARTY-NOTICES.txt"

stage_missing_git_symlinks "$skiasharp_source" "SkiaSharp-2.88.9"
stage_missing_git_symlinks "$harfbuzz_source" "HarfBuzzSharp-8.3.1.1"

cat > "$staging/REBUILDING.md" <<'EOF'
# Native source and relinking materials

This bundle contains the SkiaSharp 2.88.9 and HarfBuzzSharp 8.3.1.1 source
checkouts at the commits recorded in their NuGet package metadata. It includes
their pinned Skia and depot_tools submodules and the external repositories
resolved by each pinned Skia `DEPS` file. Git metadata is retained so upstream
build scripts can validate and update those exact revisions.

The matching application license and third-party notices are in `licenses/`.
The original source repositories retain their own copyright and license files.

On Linux x64, install the upstream build prerequisites described by each
checkout's `README.md`, then run from the corresponding checkout:

```sh
dotnet cake --target=externals-linux --buildarch=x64 --configuration=Release
```

For the SkiaSharp 2.88.9 checkout, use
`output/native/linux/x64/libSkiaSharp.so`. For the HarfBuzzSharp 8.3.1.1
checkout, use `output/native/linux/x64/libHarfBuzzSharp.so`. The two libraries
are separate dynamically loaded files in the Avalonia image; rebuild the image
with the corresponding replacement file to test a modified library.

This bundle is source and build material, not legal advice or a determination
that any particular third-party component is present in the shipped binaries.
Have counsel verify the applicable license route and distribution obligations.
EOF

tar_args=(-czf "$output_path")
for pattern in "${symlink_excludes[@]}"; do
    tar_args+=(--exclude="$pattern")
done
tar_args+=(
    --transform="s,^$(basename -- "$skiasharp_source"),SkiaSharp-2.88.9,"
    -C "$(dirname -- "$skiasharp_source")" "$(basename -- "$skiasharp_source")"
    --transform="s,^$(basename -- "$harfbuzz_source"),HarfBuzzSharp-8.3.1.1,"
    -C "$(dirname -- "$harfbuzz_source")" "$(basename -- "$harfbuzz_source")"
)
if [[ -d "$staging/symlinks/SkiaSharp-2.88.9" ]]; then
    tar_args+=(-C "$staging/symlinks" SkiaSharp-2.88.9)
fi
if [[ -d "$staging/symlinks/HarfBuzzSharp-8.3.1.1" ]]; then
    tar_args+=(-C "$staging/symlinks" HarfBuzzSharp-8.3.1.1)
fi
tar_args+=(-C "$staging" licenses REBUILDING.md)
tar "${tar_args[@]}"
(
    cd -- "$output_parent"
    sha256sum "$(basename -- "$output_path")"
) | tee "$output_path.sha256"
