FROM nginx:1.29.4-alpine@sha256:4870c12cd2ca986de501a804b4f506ad3875a0b1874940ba0a2c7f763f1855b2

COPY deploy/docker/gateway/nginx.conf /etc/nginx/nginx.conf
COPY deploy/docker/gateway/start.sh /usr/local/bin/ui-gateway-start.sh
COPY deploy/docker/gateway/index.html /usr/share/nginx/html/index.html
USER 101:101
RUN /bin/sh /usr/local/bin/ui-gateway-start.sh -t && rm -f /tmp/nginx.conf
ENTRYPOINT ["/bin/sh", "/usr/local/bin/ui-gateway-start.sh"]
CMD ["-g", "daemon off;"]
