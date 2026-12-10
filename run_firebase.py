"""Start the app in Firebase sign-in mode (reads config/firebase.web.json). Usage: python run_firebase.py [port]"""
import os
import sys

import uvicorn

os.environ["C360_AUTH"] = "firebase"
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
uvicorn.run("app:app", host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8811)
