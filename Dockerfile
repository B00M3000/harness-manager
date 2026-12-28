FROM node:24-bookworm

ARG UID=1000
ARG GID=1000
ARG CLAUDE_VERSION=2.1.358
ARG CLAUDE_ACP_VERSION=0.120.1
ARG QWEN_VERSION=0.33.1

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git openssh-client ripgrep fd-find jq less tmux \
      build-essential python3 python3-venv python3-pip \
 && rm -rf /var/lib/apt/lists/*

# Docker client only. The daemon runs in a separate container.
COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins

RUN npm install -g \
      @anthropic-ai/claude-code@${CLAUDE_VERSION} \
      @agentclientprotocol/claude-agent-acp@${CLAUDE_ACP_VERSION} \
      @qwen-code/qwen-code@${QWEN_VERSION} \
 && npm cache clean --force

# Match the VM user so files in the mounted repo keep the right owner.
RUN groupmod -o -g ${GID} node \
 && usermod -o -u ${UID} -g ${GID} node \
 && install -d -o node -g node /home/node/.accounts \
 && chown -R node:node /home/node

# Update by rebuilding, not from inside a container.
ENV DISABLE_AUTOUPDATER=1 AGY_CLI_DISABLE_AUTO_UPDATE=true

# Antigravity CLI. Google ships an install script, not an npm package, so this
# takes the latest version. AGY_REFRESH re-runs it at most once a day.
ARG AGY_REFRESH=none
RUN echo "agy refresh: ${AGY_REFRESH}" \
 && export HOME=/tmp/agy && mkdir -p "$HOME" \
 && curl -fsSL https://antigravity.google/cli/install.sh -o /tmp/agy-install.sh \
 && bash /tmp/agy-install.sh --skip-path --skip-aliases \
 && install -m 755 "$HOME/.local/bin/agy" /usr/local/bin/agy \
 && rm -rf /tmp/agy /tmp/agy-install.sh \
 && agy --version

COPY --chmod=755 harness /usr/local/bin/harness

# hm up compares this with its own version after an upgrade.
ARG HM_VERSION=dev
LABEL harness-manager.version=${HM_VERSION}

USER node
CMD ["sleep", "infinity"]
