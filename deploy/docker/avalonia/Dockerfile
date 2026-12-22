FROM mcr.microsoft.com/dotnet/sdk:11.0@sha256:d50f6bd1a60bcc7a16eb0ea542e5663a7ddba5308a35f106c53e5c4465873831 AS build
RUN printf '%s\n' \
       'Types: deb' \
       'URIs: https://snapshot.ubuntu.com/ubuntu/20261220T000000Z' \
       'Suites: resolute resolute-updates resolute-backports resolute-security' \
       'Components: main universe restricted multiverse' \
       'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' \
       > /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
       passwd=1:4.17.4-2ubuntu3.2 \
       dpkg=1.23.7ubuntu1.1 \
       perl-base=5.40.1-7ubuntu0.7 perl=5.40.1-7ubuntu0.7 \
       perl-modules-5.40=5.40.1-7ubuntu0.7 libperl5.40=5.40.1-7ubuntu0.7 \
       curl=8.18.0-1ubuntu2.9 libcurl4t64=8.18.0-1ubuntu2.9 \
       libcurl3t64-gnutls=8.18.0-1ubuntu2.9 wget=1.25.0-2ubuntu4.5 \
    && apt-get purge -y git git-man liberror-perl \
    && rm -f /usr/bin/pebble \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY apps/dotnet-avalonia/AvaloniaApp/AvaloniaApp.csproj ./apps/dotnet-avalonia/AvaloniaApp/
COPY apps/dotnet-avalonia/AvaloniaApp/packages.lock.json ./apps/dotnet-avalonia/AvaloniaApp/
RUN dotnet restore apps/dotnet-avalonia/AvaloniaApp/AvaloniaApp.csproj --locked-mode -r linux-x64 -p:SelfContained=true
COPY apps/dotnet-avalonia/AvaloniaApp ./apps/dotnet-avalonia/AvaloniaApp
RUN dotnet publish apps/dotnet-avalonia/AvaloniaApp/AvaloniaApp.csproj \
    -c Release -r linux-x64 --self-contained true --no-restore -o /out
COPY apps/dotnet-avalonia/AvaloniaApp/THIRD-PARTY-NOTICES.txt /out/THIRD-PARTY-NOTICES.txt
COPY apps/dotnet-avalonia/AvaloniaApp/MIT-LICENSE.txt /out/licenses/MIT-LICENSE.txt
RUN mkdir -p /out/licenses \
    && cp /root/.nuget/packages/skiasharp.nativeassets.linux/2.88.9/LICENSE.txt \
       /out/licenses/SkiaSharp-MIT-LICENSE.txt \
    && cp /root/.nuget/packages/skiasharp.nativeassets.linux/2.88.9/THIRD-PARTY-NOTICES.txt \
       /out/licenses/SkiaSharp-THIRD-PARTY-NOTICES.txt \
    && cp /root/.nuget/packages/harfbuzzsharp.nativeassets.linux/8.3.1.1/LICENSE.txt \
       /out/licenses/HarfBuzzSharp-MIT-LICENSE.txt \
    && cp /root/.nuget/packages/harfbuzzsharp.nativeassets.linux/8.3.1.1/THIRD-PARTY-NOTICES.txt \
       /out/licenses/HarfBuzzSharp-THIRD-PARTY-NOTICES.txt

FROM mcr.microsoft.com/dotnet/runtime:11.0@sha256:1799541dc189be2b0f17890bfa9900572769342657518de4d0fc2ceba36e76c1
RUN printf '%s\n' \
       'Types: deb' \
       'URIs: https://snapshot.ubuntu.com/ubuntu/20261220T000000Z' \
       'Suites: resolute resolute-updates resolute-backports resolute-security' \
       'Components: main universe restricted multiverse' \
       'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' \
       > /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
       passwd=1:4.17.4-2ubuntu3.2 dpkg=1.23.7ubuntu1.1 perl-base=5.40.1-7ubuntu0.7 \
       curl xvfb x11vnc novnc websockify dbus-x11 ca-certificates fontconfig \
    && mkdir -p /app /tmp/runtime /run/secrets \
    && chown -R 1000:1000 /app /tmp/runtime /run/secrets \
    && rm -f /usr/bin/pebble \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /out /app
COPY deploy/docker/avalonia/start.sh /usr/local/bin/avalonia-start.sh
RUN chmod 0755 /usr/local/bin/avalonia-start.sh
USER 1000:1000
ENV DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=0 \
    HOME=/tmp/runtime \
    XAUTHORITY=/tmp/.Xauthority \
    DISPLAY=:99
ENTRYPOINT ["/usr/local/bin/avalonia-start.sh"]
