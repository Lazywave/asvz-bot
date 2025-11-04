FROM python:3.12-trixie

# Set Zurich timezone
ENV TZ="Europe/Zurich"

# Headless Workaround
RUN apt-get -y update && DEBIAN_FRONTEND=noninteractive apt-get install -y neovim firefox-esr

# Download and install geckodriver during build
RUN wget -q https://github.com/mozilla/geckodriver/releases/download/v0.34.0/geckodriver-v0.34.0-linux64.tar.gz \
    && tar -xzf geckodriver-v0.34.0-linux64.tar.gz \
    && mv geckodriver /usr/local/bin/ \
    && chmod +x /usr/local/bin/geckodriver \
    && rm geckodriver-v0.34.0-linux64.tar.gz

# Copy source files & install dependencies
COPY src/requirements.txt .
RUN python3 -m pip install -r requirements.txt

COPY src .

CMD ["bash", "-c", "python3 asvz_bot.py"]

# CMD ["tail", "-f", "/dev/null"]
