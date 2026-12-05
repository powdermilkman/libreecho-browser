FROM ghcr.io/home-assistant/base-debian:trixie

# Chromium needs glibc, hence Debian. noVNC is the live view; x11vnc serves
# the virtual screen to it; matchbox keeps the browser window full screen.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        chromium \
        xvfb \
        x11vnc \
        novnc \
        matchbox-window-manager \
        python3 \
        python3-aiohttp \
        fonts-noto-core \
        fonts-noto-cjk \
        fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

COPY app /app
COPY run.sh /run.sh
RUN chmod a+x /run.sh

LABEL \
    io.hass.type="addon" \
    org.opencontainers.image.source="https://github.com/powdermilkman/libreecho-browser"

CMD ["/run.sh"]
