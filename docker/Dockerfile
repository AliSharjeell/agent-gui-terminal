FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    AGUI_HOST=0.0.0.0 \
    AGUI_PORT=7800 \
    PATH="/root/.local/bin:/opt/agui-venv/bin:${PATH}"

RUN apt-get update -qq && apt-get install -y -qq \
    xvfb openbox x11vnc novnc websockify xdotool scrot xclip wmctrl \
    dbus-x11 at-spi2-core fonts-dejavu-core fonts-liberation \
    galculator mousepad pcmanfm xfce4-terminal feh tint2 papirus-icon-theme gnome-themes-extra \
    xterm x11-apps curl ca-certificates jq \
    python3 python3-venv python3-pip \
    && rm -rf /var/lib/apt/lists/*

# Install Chromium/Chrome (amd64: Google Chrome .deb; arm64: chromium)
RUN ARCH="$(dpkg --print-architecture)" && \
    if [ "$ARCH" = "amd64" ]; then \
      curl -fsSL "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb" -o /tmp/chrome.deb && \
      apt-get update -qq && apt-get install -y -qq /tmp/chrome.deb && rm -f /tmp/chrome.deb && rm -rf /var/lib/apt/lists/*; \
    else \
      apt-get update -qq && apt-get install -y -qq chromium || true; \
      rm -rf /var/lib/apt/lists/*; \
    fi

# Install trycua cua-driver (best effort per architecture)
RUN curl -fsSL "https://raw.githubusercontent.com/trycua/cua/main/libs/cua-driver/scripts/install.sh" \
    | bash -s -- --no-connect --no-test || true

WORKDIR /app
COPY pyproject.toml LICENSE README.md ./
COPY src ./src
COPY skills ./skills
COPY docs ./docs

RUN python3 -m venv /opt/agui-venv && \
    /opt/agui-venv/bin/pip install --no-cache-dir -e .

EXPOSE 7800 6080-6100 9220-9240

CMD ["agui-daemon"]
