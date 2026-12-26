# Loaded automatically by gunicorn. One process with many threads keeps the
# login-lockout counters shared, and a long timeout lets slow AI replies finish.
worker_class = "gthread"
workers = 1
threads = 8
timeout = 120
graceful_timeout = 20
keepalive = 5
