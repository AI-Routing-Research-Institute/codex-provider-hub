"""Lightweight source and packaged launcher for the local proxy."""


def __getattr__(name):
    if name in {"APP_VERSION", "main", "smoke_test"}:
        from local_proxy import application
        return getattr(application, name)
    raise AttributeError(name)


if __name__ == "__main__":
    from local_proxy.startup import main
    raise SystemExit(main())
