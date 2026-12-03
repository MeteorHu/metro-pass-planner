@echo off
rem metro-pass-planner static site, started by scheduled task MetroPassPlanner.
"C:\Program Files\python\python.exe" -m http.server 80 --bind 0.0.0.0 --directory C:\metro-pass-planner\site
