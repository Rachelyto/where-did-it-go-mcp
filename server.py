"""Convenience launcher so the server can be started with `python server.py` from anywhere.

Because this file's folder is first on sys.path when it runs as a script, the
`where_did_it_go` package next to it is found without installing anything.
"""
from where_did_it_go.server import main

if __name__ == "__main__":
    main()
