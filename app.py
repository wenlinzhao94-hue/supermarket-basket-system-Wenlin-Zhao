"""Entry point of the Supermarket Basket Data Management and AI-Ready Analytics System.

Run from the project folder with:

    python -m streamlit run app.py

Set the environment variable SUPERMARKET_CONFIG to use another configuration
file (the automated interface tests use this to point at a temporary database).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.app_config import AppConfig, ConfigError  # noqa: E402
from src.data_loader import DataLoadError  # noqa: E402
from src.database_manager import DatabaseError  # noqa: E402
from src.system_services import SystemServices  # noqa: E402
from src.user_interface import UserInterface  # noqa: E402

CONFIG_ENVIRONMENT_VARIABLE = "SUPERMARKET_CONFIG"


@st.cache_resource(show_spinner="Starting the system...")
def load_services(config_path: str) -> tuple[SystemServices, str]:
    """Create the services once per server process.

    Because this function is cached, Streamlit re-runs never re-initialise the
    database or repeat the first-run import.
    """
    services = SystemServices.build(AppConfig.load(config_path))
    message = services.initialise(auto_import=True)
    return services, message


def main() -> None:
    st.set_page_config(page_title="Supermarket Basket System", layout="wide")
    config_path = os.environ.get(CONFIG_ENVIRONMENT_VARIABLE, str(PROJECT_ROOT / "config.json"))
    try:
        services, message = load_services(config_path)
    except (ConfigError, DatabaseError, DataLoadError) as error:
        st.error(f"The system could not start: {error}")
        st.stop()
        return
    UserInterface(services, message).run()


if __name__ == "__main__":
    main()
