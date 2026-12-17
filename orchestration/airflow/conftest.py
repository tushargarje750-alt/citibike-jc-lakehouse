"""Lets the tests import include/ the same way the DAGs do (`from include.alerts import ...`)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
