import os

worker_class = "_w.W"
workers = int(os.environ.get("WEB_CONCURRENCY", "1"))
bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
timeout = 120
proc_name = "svc"
