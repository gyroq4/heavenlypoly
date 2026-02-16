FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy bot code
COPY bot.py .

# Create data directories
RUN mkdir -p /app/data /app/logs

# Run the bot
CMD ["python", "bot.py"]