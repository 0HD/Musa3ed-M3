# Use an official Python runtime as a parent image
FROM python:3.11-slim

# Set the working directory to /app
WORKDIR /app

# Copy requirement list and install dependencies
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the backend code
COPY backend /app/backend
# Also copy the frontend and any documentation if needed
COPY frontend /app/frontend

# Expose port (default 5000)
EXPOSE 5000

# Set working directory to backend to run server.py
WORKDIR /app/backend

# Define default command
CMD ["python", "server.py"]
