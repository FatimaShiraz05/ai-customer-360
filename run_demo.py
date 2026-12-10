"""Start the app for the demo recording: demo sign-in (pick a fictional person) and overview charts from Snowflake.

Usage: python run_demo.py [port] [--local]
--local uses the local views instead of Snowflake (no config/snowflake.json needed). Never use demo sign-in on a server.
"""
import os
import sys

import uvicorn

os.environ["C360_AUTH"] = "dev"
if "--local" not in sys.argv:
    os.environ["C360_WAREHOUSE"] = "snowflake"
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
ports = [a for a in sys.argv[1:] if a.isdigit()]
uvicorn.run("app:app", host="127.0.0.1", port=int(ports[0]) if ports else 8813)
