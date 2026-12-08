# A tiny image for testing the action: two stages, so `target` can be tested too.
FROM busybox:1.37 AS base
ARG GREETING=hello
ARG VERSION=none
RUN echo "$GREETING" > /greeting && echo "$VERSION" > /version

FROM base AS final
CMD ["cat", "/greeting"]
