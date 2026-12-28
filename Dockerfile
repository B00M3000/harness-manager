# BASE_IMAGE is what your project needs: any image based on Debian, Ubuntu
# or Fedora (it needs apt-get or dnf, and glibc).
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
      @qwen-code/qwen-code@${QWEN_VERSION} \
 && ln -s ../node/bin/claude /opt/hm/bin/claude \
 && for t in claude-agent-acp qwen; do \
      printf '#!/bin/sh\nexec /opt/hm/node/bin/node /opt/hm/node/bin/%s "$@"\n' "$t" > /opt/hm/bin/$t; \
    done

# GitHub CLI from GitHub's apt repo, Gitea CLI (gt, the successor to tea) from
# Gitea's installer, which verifies the download. Forgejo CLI (fj) from Codeberg.
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /usr/share/keyrings/gh.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/gh.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/gh.list \
 && apt-get update && apt-get install -y gh && cp /usr/bin/gh /opt/hm/libexec/gh \
 && curl -fsSL https://gitea.com/gitea/cli/raw/branch/main/scripts/install.sh -o /tmp/gt.sh \
 && GITEA_CLI_VERSION=${GT_VERSION} GITEA_CLI_INSTALL_DIR=/opt/hm/libexec sh /tmp/gt.sh

# fj is optional: Codeberg has outages, and git pushes work without it.
RUN mkdir /tmp/fj \
 && if curl -fsSL --retry 1 --max-time 60 -o /tmp/fj.tgz "https://codeberg.org/forgejo-contrib/forgejo-cli/releases/download/v${FJ_VERSION}/forgejo-cli-$(uname -m)-linux.tar.gz" \
      && tar xzf /tmp/fj.tgz -C /tmp/fj; then \
      install -m 755 "$(find /tmp/fj -type f -name fj | head -1)" /opt/hm/libexec/fj; \
    else echo "WARNING: Codeberg is unreachable, so this image has no fj. Rebuild later to add it." >&2; fi \
 && for t in gh gt fj; do \
      [ -x /opt/hm/libexec/$t ] || continue; \
      printf '#!/bin/sh\n# Same login whichever harness account is running.\nHOME=/home/dev XDG_DATA_HOME=/home/dev/.config/data exec /opt/hm/libexec/%s "$@"\n' "$t" > /opt/hm/bin/$t; \
    done

# Antigravity CLI. Google ships an install script, not a package, so this takes
# the latest version. AGY_REFRESH re-runs it at most once a day.
ARG AGY_REFRESH=none
RUN echo "agy refresh: ${AGY_REFRESH}" \
 && curl -fsSL https://antigravity.google/cli/install.sh -o /tmp/agy.sh \
 && mkdir -p /tmp/agy && cp /root/.curlrc /tmp/agy/ \
 && HOME=/tmp/agy bash /tmp/agy.sh --dir /tmp/agy/bin \
 && install -m 755 /tmp/agy/bin/agy /opt/hm/bin/agy

COPY --from=docker:29-cli /usr/local/bin/docker /opt/hm/bin/docker
COPY --chmod=755 harness /opt/hm/bin/harness
RUN chmod 755 /opt/hm/bin/* /opt/hm/libexec/*


FROM ${BASE_IMAGE}
USER root
ARG UID=1000
ARG GID=1000
ARG EXTRA_PACKAGES=

# The dnf list is longer because Debian has tools such as find and tar already.
# fj needs OpenSSL 3. Asking for the library finds its package on Fedora 45, which has
# moved to OpenSSL 4, and on older versions.
RUN if command -v apt-get >/dev/null; then \
      apt-get update \
      && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates curl git openssh-client ripgrep fd-find jq less procps \
        build-essential python3 python3-venv ${EXTRA_PACKAGES} \
      && rm -rf /var/lib/apt/lists/*; \
    elif command -v dnf >/dev/null; then \
      dnf install -y --setopt=install_weak_deps=False \
        ca-certificates curl git openssh-clients ripgrep fd-find jq less procps-ng \
        gcc gcc-c++ make patch python3 shadow-utils findutils diffutils gawk \
        which tar gzip xz 'libssl.so.3()(64bit)' ${EXTRA_PACKAGES} \
      && dnf clean all; \
    else echo "The base image must be based on Debian, Ubuntu or Fedora: it has neither apt-get nor dnf." >&2; exit 1; fi

COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
COPY --from=tools /opt/hm /opt/hm

# "dev" gets the VM user's IDs, so files in the mounted project keep their owner.
RUN old="$(getent passwd "${UID}" | cut -d: -f1)"; [ -z "$old" ] || userdel "$old"; \
    groupadd -o -g "${GID}" dev \
 && useradd -o -u "${UID}" -g dev -m -d /home/dev -s /bin/bash dev \
 && install -d -o dev -g dev /home/dev/.accounts /home/dev/.config /home/dev/.config/git \
 && printf '%s\n' '[ -z "${HM_PROJECT:-}" ] || PS1="\[\e[1;36m\][$HM_PROJECT]\[\e[0m\] \w \$ "' >> /home/dev/.bashrc \
 && echo 'agy() { harness agy "$@"; }' >> /home/dev/.bashrc \
 && chown dev:dev /home/dev/.bashrc

# GH_PATH makes git call the gh wrapper, so GitHub logins work from every harness.
# The account folders make plain "claude" or "qwen" in a shell use the default
# account, which survives hm down.
# The bundled Node goes last, so a project's own Node wins.
ENV PATH=/opt/hm/bin:$PATH:/opt/hm/node/bin \
    GIT_CONFIG_GLOBAL=/home/dev/.config/git/config \
    GH_PATH=/opt/hm/bin/gh \
    CLAUDE_CONFIG_DIR=/home/dev/.accounts/claude/default \
    QWEN_HOME=/home/dev/.accounts/qwen/default \
    DISABLE_AUTOUPDATER=1 AGY_CLI_DISABLE_AUTO_UPDATE=true

# hm up compares this with its own version after an upgrade.
ARG HM_VERSION=dev
LABEL harness-manager.version=${HM_VERSION}

USER dev
ENTRYPOINT []
CMD ["sleep", "infinity"]
