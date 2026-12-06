# The upstream trainer image (Ubuntu 24.04). It installs its Python stacks into
# /data on first start and picks CPU packages when no NVIDIA device exists,
# which is always the case on Home Assistant OS.
FROM ghcr.io/tatertotterson/microwakeword:v49.4

RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/*

COPY nginx.conf /etc/nginx/nginx.conf
COPY run-addon.sh /run-addon.sh
RUN chmod a+x /run-addon.sh

LABEL \
    io.hass.type="addon" \
    org.opencontainers.image.source="https://github.com/powdermilkman/libreecho-browser"

CMD ["/run-addon.sh"]
