FROM python:3.12-trixie

# Set Zurich timezone
ENV TZ="Europe/Zurich"

# Download and install geckodriver during build including headless workaround
RUN apt-get -y update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends firefox-esr wget ca-certificates \
    && wget -q https://github.com/mozilla/geckodriver/releases/download/v0.37.1/geckodriver-v0.37.1-linux64.tar.gz \
    && tar -xzf geckodriver-v0.37.1-linux64.tar.gz \
    && mv geckodriver /usr/local/bin/ \
    && chmod +x /usr/local/bin/geckodriver \
    && rm geckodriver-v0.37.1-linux64.tar.gz \
    && rm -rf /var/lib/apt/lists/*

# Copy source files & install dependencies
COPY src/requirements.txt .
RUN python3 -m pip install -r requirements.txt

COPY src .

CMD ["python3", "asvz_bot.py"]
