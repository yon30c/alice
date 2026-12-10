"""Alice Desktop application entry point."""

from .qt_app import AliceDesktop, main

__all__ = ["AliceDesktop", "main"]


if __name__ == "__main__":
    main()
