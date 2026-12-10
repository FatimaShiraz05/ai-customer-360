"""Start the app in Firebase sign-in mode (reads config/firebase.web.json).

Usage: python run_firebase.py [port] [--snowflake]
--snowflake reads the overview charts from Snowflake (config/snowflake.json) instead of the local views.
"""
import os
import sys

import uvicorn

os.environ["C360_AUTH"] = "firebase"
if "--snowflake" in sys.argv:
    os.environ["C360_WAREHOUSE"] = "snowflake"
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
ports = [a for a in sys.argv[1:] if a.isdigit()]
uvicorn.run("app:app", host="127.0.0.1", port=int(ports[0]) if ports else 8811)
