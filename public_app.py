"""Read-only Streamlit entry point for the curated public snapshot."""

from app import main


if __name__ == "__main__":
    main(public=True)
