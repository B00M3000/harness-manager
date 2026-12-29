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
      @qwen-code/qwen-code@${QWEN_VERSION} \
 && ln -s ../node/bin/claude /opt/hm/bin/claude \
 && for t in claude-agent-acp qwen; do \
      printf '#!/bin/sh\nexec /opt/hm/node/bin/node /opt/hm/node/bin/%s "$@"\n' "$t" > /opt/hm/bin/$t; \
    done \
 && cli="$(find /opt/hm/node/lib/node_modules -path '*/claude-agent-sdk-linux-*/claude' -type f | grep -v musl | head -n 1)" \
 && test -x "$cli" && ln -s "$cli" /opt/hm/libexec/claude-of-acp

# For agents that give each other work. Pinned: small versions change its command line.
ARG ACPX_VERSION=0.27.4
RUN npm install -g --prefix /opt/hm/node --ignore-scripts acpx@${ACPX_VERSION}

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
      printf '#!/bin/sh\nexec /opt/hm/libexec/git-login run %s "$@"\n' "$t" > /opt/hm/bin/$t; \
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
COPY --chmod=755 qwen-models /opt/hm/libexec/qwen-models
COPY --chmod=755 git-login /opt/hm/libexec/git-login
COPY --chmod=755 claude-worker /opt/hm/libexec/claude-worker
COPY --chmod=755 acpx /opt/hm/bin/acpx
COPY --chmod=755 hm-msg /opt/hm/bin/hm-msg
COPY --chmod=644 acpx-completion.bash /opt/hm/acpx-completion.bash
COPY skills /opt/hm/skills
# acpx finds a saved conversation by the exact command, so this path must never change.
RUN ln -s bin/harness /opt/hm/launch \
 && chmod 755 /opt/hm/bin/* /opt/hm/libexec/* && chmod -R a+rX /opt/hm/skills


FROM ${BASE_IMAGE}
USER root
ARG UID=1000
ARG GID=1000
ARG EXTRA_PACKAGES=

RUN command -v apt-get >/dev/null || { echo "The base image must be based on Debian or Ubuntu." >&2; exit 1; }
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates curl git openssh-client ripgrep fd-find jq less procps \
      build-essential python3 python3-venv ${EXTRA_PACKAGES} \
 && rm -rf /var/lib/apt/lists/*

COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
COPY --from=tools /opt/hm /opt/hm
# A login made with fj, gt or gh themselves also works for plain git.
RUN git config --system --add credential.helper /opt/hm/libexec/git-login

# "dev" gets the VM user's IDs, so files in the mounted project keep their owner.
RUN old="$(getent passwd "${UID}" | cut -d: -f1)"; [ -z "$old" ] || userdel "$old"; \
    groupadd -o -g "${GID}" dev \
 && useradd -o -u "${UID}" -g dev -m -d /home/dev -s /bin/bash dev \
 && install -d -o dev -g dev /home/dev/.accounts /home/dev/.config /home/dev/.config/git \
 && printf '%s\n' '[ -z "${HM_PROJECT:-}" ] || PS1="\[\e[1;36m\][$HM_PROJECT]\[\e[0m\] \w \$ "' >> /home/dev/.bashrc \
 && printf '%s\n' 'agy() { harness agy "$@"; }' '. /opt/hm/acpx-completion.bash' >> /home/dev/.bashrc \
 && chown dev:dev /home/dev/.bashrc

# The skill that tells agents how to use acpx, where Claude Code and Qwen Code look.
# harness does the same for Antigravity.
RUN mkdir -p /etc/claude-code/.claude/skills \
 && install -d -o dev -g dev /home/dev/.agents /home/dev/.agents/skills \
 && ln -s /opt/hm/skills/hm-agents /etc/claude-code/.claude/skills/hm-agents \
 && ln -s /opt/hm/skills/hm-agents /home/dev/.agents/skills/hm-agents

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
