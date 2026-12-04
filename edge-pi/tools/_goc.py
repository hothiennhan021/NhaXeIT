"""Cho các script trong tools/ import được config.py, phan_cung.py ở thư mục gốc dự án."""
import os
import sys

GOC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(GOC)
sys.path.insert(0, GOC)
