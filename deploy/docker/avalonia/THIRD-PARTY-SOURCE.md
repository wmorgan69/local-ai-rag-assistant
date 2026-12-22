# Avalonia native third-party source

The Linux Avalonia image uses `SkiaSharp.NativeAssets.Linux` 2.88.9 and
`HarfBuzzSharp.NativeAssets.Linux` 8.3.1.1. Their package metadata pins the
upstream source repository to `dotnet/SkiaSharp` commits
`9699cdf046a989423a5e5eca68e7fd813486d81c` and
`64f24b1cddb68d30ec0ac6b661964178fc21d5ec`, respectively.

To prepare the source checkouts on a Linux x64 host:

```sh
git clone --filter=blob:none --no-checkout https://github.com/dotnet/SkiaSharp.git SkiaSharp-2.88.9
git -C SkiaSharp-2.88.9 checkout --detach 9699cdf046a989423a5e5eca68e7fd813486d81c
git -C SkiaSharp-2.88.9 submodule update --init --depth 1 externals/skia externals/depot_tools
python3 SkiaSharp-2.88.9/externals/skia/tools/git-sync-deps

git clone --filter=blob:none --no-checkout https://github.com/dotnet/SkiaSharp.git HarfBuzzSharp-8.3.1.1
git -C HarfBuzzSharp-8.3.1.1 checkout --detach 64f24b1cddb68d30ec0ac6b661964178fc21d5ec
git -C HarfBuzzSharp-8.3.1.1 submodule update --init --depth 1 externals/skia externals/depot_tools
python3 HarfBuzzSharp-8.3.1.1/externals/skia/tools/git-sync-deps
```

The pinned parent commits record the exact Skia and depot_tools submodule
revisions. `git-sync-deps` retrieves the additional source dependencies at the
revisions recorded in each checkout's `externals/skia/DEPS`.

The packager also requires the restored NuGet package files for both Linux
native-assets packages in the standard `~/.nuget/packages` cache. Set
`NUGET_PACKAGES` if the cache is elsewhere.

Create a companion archive and checksum from the repository root:

```sh
bash deploy/docker/avalonia/package-native-source.sh \
  ./dist/avalonia-native-source.tar.gz \
  ./SkiaSharp-2.88.9 \
  ./HarfBuzzSharp-8.3.1.1
```

The archive retains Git metadata and synced source dependencies so the upstream
native build scripts can be used. `REBUILDING.md` inside the archive records the
build commands and which library output corresponds to each NuGet package.
The packager restores Git-indexed symlinks in the archive when a Windows
checkout represents them as regular files.
Publish the archive and its `.sha256` file alongside the corresponding image.
Verify it from that directory with
`sha256sum -c avalonia-native-source.tar.gz.sha256`. Do not treat the archive
or notices as legal sign-off. The upstream notice
bundle contains alternative license terms, so counsel must confirm which
components are actually present and which license route applies before
redistribution.
