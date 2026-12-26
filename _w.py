from uvicorn.workers import UvicornWorker

class W(UvicornWorker):
    CONFIG_KWARGS = {"server_header": False, "date_header": False, "loop": "auto", "http": "auto"}
