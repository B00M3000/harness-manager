# BASE_IMAGE is what your project needs: any Debian or Ubuntu based image.
# The harnesses come from the "tools" stage, with their own Node, so they do not
# replace whatever Node or Python the base image has.
ARG BASE_IMAGE=node:24-trixie

# Older than the bases on purpose: anything compiled here also runs on newer systems.
FROM node:24-bookworm AS tools
# Every curl below retries, including on server errors, so one outage of a minute
# or so does not fail the build.
RUN printf 'retry = 6\nretry-all-errors\nretry-max-time = 300\nconnect-timeout = 20\n' > /root/.curlrc
ARG CLAUDE_VERSION=2.1.358
ARG CLAUDE_ACP_VERSION=0.120.1
ARG QWEN_VERSION=0.33.1
ARG GT_VERSION=2.3.0
ARG FJ_VERSION=0.7.0

RUN mkdir -p /opt/hm/bin /opt/hm/node/bin /opt/hm/libexec \
 && cp /usr/local/bin/node /opt/hm/node/bin/ \
 && npm install -g --prefix /opt/hm/node \
      @anthropic-ai/claude-code@${CLAUDE_VERSION} \
      @agentclientprotocol/claude-agent-acp@${CLAUDE_ACP_VERSION} \
      @qwen-code/qwen-code@${QWEN_VERSION}

# Gitea CLI (gt, the successor to tea) from Gitea's installer, which verifies the
# download.
RUN curl -fsSL https://gitea.com/gitea/cli/raw/branch/main/scripts/install.sh -o /tmp/gt.sh \
 && GITEA_CLI_VERSION=${GT_VERSION} GITEA_CLI_INSTALL_DIR=/opt/hm/libexec sh /tmp/gt.sh

# "hm build" sets this to the date. Everything below it is fetched again when that
# changes, so a build never uses packages that are more than a day old.
ARG REFRESH=none

# Forgejo CLI (fj) from Codeberg. Optional: Codeberg has outages, and git pushes work
# without it. "hm update fj" can add it later.
RUN echo "refresh: ${REFRESH}" && mkdir /tmp/fj \
 && if curl -fsSL --retry 1 --max-time 60 -o /tmp/fj.tgz "https://codeberg.org/forgejo-contrib/forgejo-cli/releases/download/v${FJ_VERSION}/forgejo-cli-$(uname -m)-linux.tar.gz" \
      && tar xzf /tmp/fj.tgz -C /tmp/fj; then \
      install -m 755 "$(find /tmp/fj -type f -name fj | head -1)" /opt/hm/libexec/fj; \
    else echo "WARNING: Codeberg is unreachable, so this image has no fj. Add it later: hm update fj" >&2; fi

# GitHub CLI from GitHub's apt repo.
RUN echo "refresh: ${REFRESH}" \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /usr/share/keyrings/gh.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/gh.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/gh.list \
 && apt-get update && apt-get install -y gh && cp /usr/bin/gh /opt/hm/libexec/gh

# Antigravity CLI. Google ships an install script, not a package, so this takes
# the latest version.
RUN echo "refresh: ${REFRESH}" \
 && curl -fsSL https://antigravity.google/cli/install.sh -o /tmp/agy.sh \
 && mkdir -p /tmp/agy && cp /root/.curlrc /tmp/agy/ \
 && HOME=/tmp/agy bash /tmp/agy.sh --dir /tmp/agy/bin \
 && install -m 755 /tmp/agy/bin/agy /opt/hm/libexec/agy

COPY --from=docker:29-cli /usr/local/bin/docker /opt/hm/bin/docker
# hm mounts this folder from the host at /opt/hm-host, so projects get new versions
# without a new image. This copy is for when that is missing.
COPY container/ /opt/hm/
RUN chmod 755 /opt/hm/bin/* /opt/hm/libexec/*


FROM ${BASE_IMAGE}
USER root
ARG UID=1000
ARG GID=1000

RUN command -v apt-get >/dev/null || { echo "The base image must be based on Debian or Ubuntu." >&2; exit 1; }
ARG REFRESH=none
RUN echo "refresh: ${REFRESH}" && export DEBIAN_FRONTEND=noninteractive \
 && apt-get update && apt-get upgrade -y \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl git openssh-client ripgrep fd-find jq less procps sudo \
      build-essential python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
COPY --from=tools /opt/hm /opt/hm

# "dev" gets the VM user's IDs, so files in the mounted project keep their owner.
RUN old="$(getent passwd "${UID}" | cut -d: -f1)"; [ -z "$old" ] || userdel "$old"; \
    groupadd -o -g "${GID}" dev \
 && useradd -o -u "${UID}" -g dev -m -d /home/dev -s /bin/bash dev

# A project's own packages. Last, so that projects share everything above.
ARG EXTRA_PACKAGES=
RUN [ -z "${EXTRA_PACKAGES}" ] || { apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ${EXTRA_PACKAGES} \
 && rm -rf /var/lib/apt/lists/*; }

# sudo, dev's home folder, and lists of what is installed.
RUN /opt/hm/lib/setup

# GH_PATH makes git call the gh wrapper, so GitHub logins work from every harness.
# The account folders make plain "claude" or "qwen" in a shell use the default
# account, which survives hm down.
# /opt/hm-host is hm's folder on the host and wins over the copy in the image. Then
# come programs you install in the home folder. The bundled Node goes last, so a
# project's own Node wins. "hm" sets the same PATH when it converts a 0.2.x container.
ENV PATH=/opt/hm-host/bin:/opt/hm/bin:/home/dev/.local/bin:/home/dev/.npm-global/bin:/home/dev/.cargo/bin:/home/dev/go/bin:$PATH:/opt/hm/node/bin \
    GIT_CONFIG_GLOBAL=/home/dev/.config/git/config \
    GH_PATH=/opt/hm/bin/gh \
    CLAUDE_CONFIG_DIR=/home/dev/.accounts/claude/default \
    QWEN_HOME=/home/dev/.accounts/qwen/default \
    DISABLE_AUTOUPDATER=1 AGY_CLI_DISABLE_AUTO_UPDATE=true

# hm builds again before it makes a new project from an image without this layout.
ARG HM_VERSION=dev
LABEL harness-manager.version=${HM_VERSION} harness-manager.layout=1

USER dev
ENTRYPOINT []
CMD ["sleep", "infinity"]
