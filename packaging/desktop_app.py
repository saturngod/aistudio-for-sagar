"""PyInstaller entry point for the desktop app."""

import multiprocessing

from studio_bridge.desktop import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
